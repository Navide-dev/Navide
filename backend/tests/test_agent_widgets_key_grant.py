"""mobile.widgetKey grants: field checks before anything is signed, and the
signed message itself, which the phones verify byte for byte."""

from __future__ import annotations

import ast
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from agent_team_backend.agent_widgets import crypto
from agent_team_backend.agent_widgets.relay import MemoryRelay

# The vector the phones test against too: public test values, not keys anyone holds.
VECTOR = {
    "device_id": "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35",
    "phone_id": "ph_q8Xk2LmN0pRs4TuV",
    "req_id": "Zm9vYmFyYmF6cXV4MTIzNA",
    "xpub": "B" * 42 + "A",
    "epk": "C" * 42 + "A",
    "ke": 3,
    "digest": "eea717bb32b2aa966c1ce8efc59a6bbb6b96a06b9be70850753e8906ec6bc235",
    "account_sign_pub": "D" * 42 + "A",
    "removed": [],
}
# Two removed computers, given unsorted: the message signs them sorted.
REMOVED = ["c7e4b2a9-0d13-4f6e-9a58-2b7c1e3d4f60", "5a9e0c42-7b1f-4d38-a6e2-91c3f0d8b7a4"]


@pytest.mark.parametrize(("req_id", "removed", "expected"), [
    ("Zm9vYmFyYmF6cXV4MTIzNA", [], "91e1f5edb04d3d956fd0103ca838388b34a5cf0aa84bcfc2040e285d3e95bca4"),
    ("Zm9vYmFyYmF6cXV4MTIzNA", REMOVED, "78667dd9a8411cf6fc8cd1895a5466e29957ebbef4fec10a5338e2d2fc93e5b7"),
    ("rotate:3", [], "77c734855bbbe38a186005a36b081f8f84e49d898d0d57db2877851be4ac68f3"),
    ("rotate:3", REMOVED, "5f4525d955fdee6a4ec59fce1a1868117ca24fe10dc46f51b67cf5b89451dee9"),
])
def test_the_shared_vector_signs_this_exact_message(req_id: str, removed: list, expected: str) -> None:
    message = crypto.key_grant_message(**{**VECTOR, "req_id": req_id, "removed": removed})
    assert message == "\n".join(["navide/mobile-widget-key-grant/v2", VECTOR["device_id"], VECTOR["phone_id"],
                                  req_id, VECTOR["xpub"], VECTOR["epk"], "3", VECTOR["digest"],
                                  VECTOR["account_sign_pub"], ",".join(sorted(removed))]).encode("utf-8")
    assert crypto.sha256hex(message) == expected
    fields = {k: v for k, v in VECTOR.items() if k not in ("epk", "digest")}
    crypto.check_key_grant_fields(**{**fields, "req_id": req_id, "removed": removed})


# protocol.md "Test vectors" for grant v2: the pairing Ed25519 seed is bytes 32..63; the key material
# is built here at runtime from those byte ranges, only the expected signatures are written down.
SPEC = {
    "device_id": "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35", "phone_id": "9b1d2c3e-4f5a-4b6c-8d7e-1f2a3b4c5d6e",
    "req_id": "rotate:2", "xpub": crypto.data_key_public(X25519PrivateKey.from_private_bytes(bytes(range(64, 96)))),
    "epk": crypto.b64url(bytes(range(96, 128))), "ke": 2,
    "digest": crypto.sha256hex(bytes(range(12)) + bytes(range(128, 176))),
    "account_sign_pub": "Pg14omFfwrzic21j3bsZ9sgzSEf8epu3kGk03PhRn9k",
}


@pytest.mark.parametrize(("removed", "sig"), [
    ([], "u6MWl0OU4I9AlEZd5-9hxlrkScrT0tTJ2erVgEIv1IXkt4osd22FYGkWlqoqUGKQOcl-ihueMs5Z7hN-in5YCg"),
    (["a1b2c3d4-0000-4000-8000-000000000002", "a1b2c3d4-0000-4000-8000-000000000001"],
     "e1gQI3AEYl-dCVqvg12ptV5RH38KqhgLEPKYG1Ht43NgO5SswK5q-tSy0z4BG7O7zo1no_xDcTgm9bT6YPO3DA"),
    (["a1b2c3d4-lower-0001", "Z9-desk.mini:01", "A1B2C3D4-UPPER-0001"],  # byte order: upper case first
     "oLu-XZhBBnaA97mws6pH72EeX4Jd2AWXZtGpiwcZaDtZz9Z0BHr7PRIGGZPADd9WE8uLzrppx0hUqY_s4_XaDg"),
])
def test_the_protocol_vectors(removed: list, sig: str) -> None:
    signer = Ed25519PrivateKey.from_private_bytes(bytes(range(32, 64)))
    assert crypto.b64url(signer.sign(crypto.key_grant_message(**SPEC, removed=removed))) == sig


def test_a_grant_never_lists_its_own_computer() -> None:
    fields = _fields()
    with pytest.raises(ValueError):
        crypto.check_key_grant_fields(**{**fields, "removed": [fields["device_id"]]})


def _fields(**change) -> dict:
    fields = {"ke": 1, "device_id": str(uuid.uuid4()), "phone_id": "ph_" + "a" * 16, "req_id": "r" * 22,
              "xpub": crypto.data_key_public(X25519PrivateKey.generate()),
              "account_sign_pub": VECTOR["account_sign_pub"], "removed": []}
    fields.update(change)
    return fields


@pytest.mark.parametrize("change", [
    {}, {"req_id": "rotate:1"}, {"req_id": "x"}, {"req_id": "a" * 64}, {"phone_id": "a" * 64},
    {"ke": 12, "req_id": "rotate:12"}, {"removed": REMOVED}, {"removed": [f"device-{i:03}" for i in range(64)]},
    {"removed": ["Z9-desk.mini:01", "a" * 128]},
])
def test_valid_fields_sign_the_v2_string(change: dict) -> None:
    fields = _fields(**change)
    signer = Ed25519PrivateKey.generate()
    grant = crypto.key_grant(k=crypto.random_key(), signer=signer, **fields)
    digest = crypto.sha256hex(crypto.from_b64url(grant["nonce"]) + crypto.from_b64url(grant["ct"]))
    signed = (f"navide/mobile-widget-key-grant/v2\n{fields['device_id']}\n{fields['phone_id']}\n{fields['req_id']}\n"
              f"{fields['xpub']}\n{grant['epk']}\n{fields['ke']}\n{digest}\n{fields['account_sign_pub']}\n"
              f"{','.join(sorted(fields['removed']))}")
    signer.public_key().verify(crypto.from_b64url(grant["sig"]), signed.encode("utf-8"))
    assert grant["removed"] == sorted(fields["removed"])


def test_without_removed_a_grant_is_v1_and_carries_no_removed() -> None:
    fields = _fields(removed=None)
    signer = Ed25519PrivateKey.generate()
    grant = crypto.key_grant(k=crypto.random_key(), signer=signer, **fields)
    assert "removed" not in grant
    digest = crypto.sha256hex(crypto.from_b64url(grant["nonce"]) + crypto.from_b64url(grant["ct"]))
    signed = (f"navide/mobile-widget-key-grant/v1\n{fields['device_id']}\n{fields['phone_id']}\n{fields['req_id']}\n"
              f"{fields['xpub']}\n{grant['epk']}\n{fields['ke']}\n{digest}\n{fields['account_sign_pub']}")
    signer.public_key().verify(crypto.from_b64url(grant["sig"]), signed.encode("utf-8"))


def test_a_memory_relay_carries_removed_unless_told_otherwise() -> None:
    relay = MemoryRelay(device_id="computer-a")
    assert relay.grant_removed() is True
    relay.carries_grant_removed = False
    assert relay.grant_removed() is False


NOT_CANONICAL = VECTOR["xpub"][:-1] + "B"  # stray bits in the last character


@pytest.mark.parametrize("change", [
    # a separator
    {"phone_id": "ph_a\nb"}, {"req_id": "r1\n2"}, {"device_id": "dev\n1"}, {"phone_id": "ph_a\n"},
    {"req_id": "rotate:1\n"}, {"xpub": VECTOR["xpub"] + "\n"},
    # empty
    {"phone_id": ""}, {"req_id": ""}, {"device_id": ""}, {"xpub": ""}, {"account_sign_pub": ""},
    # too long
    {"phone_id": "a" * 65}, {"req_id": "a" * 65}, {"device_id": "a" * 65},
    {"xpub": VECTOR["xpub"] + "A"}, {"account_sign_pub": VECTOR["account_sign_pub"] + "AAAA"},
    # otherwise malformed
    {"phone_id": "ph a"}, {"req_id": "rotate:2"}, {"req_id": "rotate:01"}, {"req_id": "rotate:"},
    {"xpub": VECTOR["xpub"][:-1]}, {"xpub": NOT_CANONICAL}, {"xpub": VECTOR["xpub"][:-1] + "="},
    {"account_sign_pub": "+" * 43}, {"phone_id": None}, {"xpub": None},
    {"ke": 0}, {"ke": -1}, {"ke": True}, {"ke": 1.0}, {"ke": "1"},
    # removed
    {"removed": "a1b2c3d4,e5"}, {"removed": ["a1b2c3d4,e5f6"]}, {"removed": ["a1b2c3d4\ne5"]},
    {"removed": [""]}, {"removed": ["short"]}, {"removed": ["a" * 129]}, {"removed": ["a1b2c3d4 e5"]},
    {"removed": ["a1b2c3d4/e5"]}, {"removed": [1]}, {"removed": ["a1b2c3d4", "a1b2c3d4"]},
    {"removed": [f"device-{i:03}" for i in range(65)]},
])
def test_a_bad_field_is_refused_before_signing(change: dict) -> None:
    fields = _fields(**change)


    signed: list = []
    signer = Ed25519PrivateKey.generate()

    class Watch:
        def sign(self, data: bytes) -> bytes:
            signed.append(data)
            return signer.sign(data)

    with pytest.raises(ValueError):
        crypto.check_key_grant_fields(**fields)
    with pytest.raises(ValueError):
        crypto.key_grant(k=crypto.random_key(), signer=Watch(), **fields)  # type: ignore[arg-type]
    assert signed == []


def test_add_removed_keeps_the_newest_64_each_once() -> None:
    a, b = "device-a1", "device-b1"
    assert crypto.add_removed([], {b, a}) == [a, b]
    assert crypto.add_removed([a, b], [a]) == [b, a]  # leaving again: now the newest
    full = [f"device-{i:03}" for i in range(64)]
    assert crypto.add_removed(full, ["device-new"]) == full[1:] + ["device-new"]
    crypto.check_removed(crypto.add_removed(full, [f"leaving-{i:03}" for i in range(70)]))


# ---- nothing but the pairing flow signs a pairing frame ------------------------------

PACKAGE = Path(__file__).resolve().parents[1] / "agent_team_backend"
SIGNERS = {"sign_message", "sign_message_v2"}


def _references(tree: ast.AST) -> list[ast.AST]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in SIGNERS:
            found.append(node)
        elif isinstance(node, ast.Name) and node.id in SIGNERS:
            found.append(node)
        elif isinstance(node, ast.ImportFrom) and any(a.name in SIGNERS for a in node.names):
            found.append(node)
    return found


def _functions(tree: ast.AST) -> list[ast.AST]:
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _innermost(functions: list[ast.AST], node: ast.AST) -> ast.AST | None:
    holding = [f for f in functions if f.lineno <= node.lineno <= f.end_lineno]
    return max(holding, key=lambda f: f.lineno, default=None)


def _pairing_guard(function: ast.AST) -> ast.If | None:
    for node in ast.walk(function):
        if isinstance(node, ast.If) and "device_pairing.parse" in ast.unparse(node.test) \
                and any(isinstance(n, ast.Return) for n in node.body):
            return node
    return None


def test_every_message_signature_is_made_after_the_pairing_guard() -> None:
    sites = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if path.name == "device_signing.py" and path.parent == PACKAGE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions = _functions(tree)
        for ref in _references(tree):
            sites.append((path.relative_to(PACKAGE).as_posix(), ref, _innermost(functions, ref)))
    assert sites, "no signing call found: the scan itself is broken"
    for where, ref, function in sites:
        label = f"{where}:{ref.lineno}"
        assert function is not None, f"{label} signs outside any function"
        if function.name == "_send_pair_frame":
            continue
        guard = _pairing_guard(function)
        assert guard is not None, f"{label} ({function.name}) signs a message without the pairing guard"
        assert ref.lineno > guard.end_lineno, f"{label} ({function.name}) signs before the pairing guard"
    assert {f.name for _, _, f in sites} == {"send_message", "_send_pair_frame"}
