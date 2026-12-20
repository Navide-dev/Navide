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
}


@pytest.mark.parametrize(("req_id", "expected"), [
    ("Zm9vYmFyYmF6cXV4MTIzNA", "27d1f2f6367ef39318e7bc9b26c1c4cc77a186c1740c23eec0b38a7a722a9b25"),
    ("rotate:3", "f97220e396e3e674e2d6554524ce9376a10ba92b85d9eddcb8db806000a0a62d"),
])
def test_the_shared_vector_signs_this_exact_message(req_id: str, expected: str) -> None:
    message = crypto.key_grant_message(**{**VECTOR, "req_id": req_id})
    assert message == "\n".join(["navide/mobile-widget-key-grant/v1", VECTOR["device_id"], VECTOR["phone_id"],
                                  req_id, VECTOR["xpub"], VECTOR["epk"], "3", VECTOR["digest"],
                                  VECTOR["account_sign_pub"]]).encode("utf-8")
    assert crypto.sha256hex(message) == expected
    fields = {k: v for k, v in VECTOR.items() if k not in ("epk", "digest")}
    crypto.check_key_grant_fields(**{**fields, "req_id": req_id})


def _fields(**change) -> dict:
    fields = {"ke": 1, "device_id": str(uuid.uuid4()), "phone_id": "ph_" + "a" * 16, "req_id": "r" * 22,
              "xpub": crypto.data_key_public(X25519PrivateKey.generate()),
              "account_sign_pub": VECTOR["account_sign_pub"]}
    fields.update(change)
    return fields


@pytest.mark.parametrize("change", [
    {}, {"req_id": "rotate:1"}, {"req_id": "x"}, {"req_id": "a" * 64}, {"phone_id": "a" * 64},
    {"ke": 12, "req_id": "rotate:12"},
])
def test_valid_fields_sign_the_same_string_as_before(change: dict) -> None:
    fields = _fields(**change)
    signer = Ed25519PrivateKey.generate()
    grant = crypto.key_grant(k=crypto.random_key(), signer=signer, **fields)
    digest = crypto.sha256hex(crypto.from_b64url(grant["nonce"]) + crypto.from_b64url(grant["ct"]))
    before = (f"navide/mobile-widget-key-grant/v1\n{fields['device_id']}\n{fields['phone_id']}\n{fields['req_id']}\n"
              f"{fields['xpub']}\n{grant['epk']}\n{fields['ke']}\n{digest}\n{fields['account_sign_pub']}")
    signer.public_key().verify(crypto.from_b64url(grant["sig"]), before.encode("utf-8"))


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
