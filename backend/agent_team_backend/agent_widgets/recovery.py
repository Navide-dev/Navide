"""The recovery code: how a computer that does not hold ``R`` joins the account.

``recovery`` on the relay is ``R`` wrapped with the code (protocol "The
account's keys"): Argon2id over the code, then AES-256-GCM with additional
data ``navide/widget-recovery/v1``, stored as ``{salt, params, nonce, ct}``.

The code is 24 Crockford base32 characters (no I, L, O, U), shown in six
groups of four. Typing is forgiving: case, spaces and hyphens are ignored,
O reads as 0 and I or L as 1.

A newly made code waits in an owner-only file
(``secret_files.write_private``: 0600 on macOS and Linux, DPAPI on Windows)
until the user confirms they wrote it down, then it is erased. Neither the
code nor ``R`` is ever logged or put in an exception message.
"""

from __future__ import annotations

import hmac
import json
import logging
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from agent_team_backend.applog import app_data_dir
from agent_team_backend.osplat import secret_files

from . import crypto

log = logging.getLogger(__name__)

PENDING_CODE_FILENAME = "agent-widget-recovery.pending.json"
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LEN = 24
GROUP = 4
AAD = "navide/widget-recovery/v1"
SALT_LEN = 16
PARAMS = {"alg": "argon2id", "v": 19, "m": 65536, "t": 3, "p": 4}
#: The most a stored ``recovery`` may ask of this computer: a relay cannot
#: make opening it cost more than this.
MAX_M, MAX_T, MAX_P = 262144, 10, 8
#: Whether the account window shows a new recovery code and takes one typed in.
#: Without that no widget relay is set, so no account keys are made whose code
#: nobody could see. Turned on in the change that wires AccountModal.vue;
#: test_agent_widgets_recovery.py holds the two together.
RECOVERY_CODE_IN_WINDOW = False
_TYPED = str.maketrans({"O": "0", "I": "1", "L": "1"})
_lock = threading.Lock()


class BadRecoveryCode(ValueError):
    """What was typed is not a recovery code (wrong length or a letter the code never uses)."""


class WrongRecoveryCode(Exception):
    """A well-formed code that does not open the account's ``recovery``."""


class RecoveryChanged(Exception):
    """Another computer replaced the account's ``recovery`` first: this
    computer's new code was dropped and opens nothing."""


class NoAccountRecovery(Exception):
    """The account has no keys, or no ``recovery``, to join with yet."""


def new_recovery_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def format_code(code: str) -> str:
    """The code as it is shown: six groups of four, joined by hyphens."""
    return "-".join(code[i:i + GROUP] for i in range(0, len(code), GROUP))


def normalize_code(text: Any) -> str:
    if not isinstance(text, str):
        raise BadRecoveryCode("the recovery code must be text")
    code = "".join(text.split()).replace("-", "").upper().translate(_TYPED)
    if len(code) != CODE_LEN or any(ch not in ALPHABET for ch in code):
        raise BadRecoveryCode("not a recovery code")
    return code


def _checked_params(params: Any) -> dict[str, int]:
    if not isinstance(params, dict) or params.get("alg") != "argon2id" or params.get("v") != 19:
        raise ValueError("unsupported recovery parameters")
    out: dict[str, int] = {}
    for name, top in (("m", MAX_M), ("t", MAX_T), ("p", MAX_P)):
        value = params.get(name)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > top:
            raise ValueError("recovery parameters out of range")
        out[name] = value
    if out["m"] < 8 * out["p"]:
        raise ValueError("recovery parameters out of range")
    return out


def _derive(code: str, salt: bytes, params: dict[str, int]) -> bytes:
    return Argon2id(salt=salt, length=crypto.KEY_LEN, iterations=params["t"], lanes=params["p"],
                    memory_cost=params["m"]).derive(code.encode("ascii"))


def wrap_recovery(r: bytes, code: str) -> dict[str, Any]:
    """``recovery`` ``{salt, params, nonce, ct}``: ``R`` under the code."""
    salt = secrets.token_bytes(SALT_LEN)
    key = _derive(normalize_code(code), salt, PARAMS)
    nonce, ct = crypto._seal(key, r, AAD)
    return {"salt": crypto.b64url(salt), "params": dict(PARAMS), "nonce": nonce, "ct": ct}


def open_recovery(blob: Any, code: Any) -> bytes:
    """``R`` from the stored ``recovery``.

    Raises :class:`BadRecoveryCode` for text that is not a code,
    :class:`WrongRecoveryCode` when the code does not open it, and ValueError
    for a blob that is malformed or asks for more work than :data:`MAX_M`,
    :data:`MAX_T`, :data:`MAX_P`.
    """
    typed = normalize_code(code)
    if not isinstance(blob, dict):
        raise ValueError("malformed recovery")
    params = _checked_params(blob.get("params"))
    salt = crypto.from_b64url(blob.get("salt"))
    if len(salt) < 8:
        raise ValueError("malformed recovery")
    key = _derive(typed, salt, params)
    try:
        r = crypto._open(key, blob.get("nonce"), blob.get("ct"), AAD)
    except InvalidTag as exc:
        raise WrongRecoveryCode() from exc
    if len(r) != crypto.KEY_LEN:
        raise ValueError("malformed recovery")
    return r


def pending_code_path() -> Path:
    return app_data_dir() / PENDING_CODE_FILENAME


_NO_BASE = object()


def save_pending_code(code: str, *, created_at: str | None = None, replaces: Any = _NO_BASE,
                      blob: dict[str, Any] | None = None) -> None:
    """For a replacement, ``blob`` is the ``recovery`` sent and ``replaces``
    the ``nonce`` of the one it is sent over (None when there was none): an
    interrupted replacement is settled by reading which of them the relay
    holds, and sent again only as that same blob."""
    doc: dict[str, Any] = {"code": code,
                           "createdAt": created_at or datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if replaces is not _NO_BASE:
        doc["replaces"] = replaces
    if blob is not None:
        doc["blob"] = blob
    with _lock:
        secret_files.write_private(pending_code_path(), json.dumps(doc).encode("utf-8"))


def pending_recovery_code() -> dict[str, Any] | None:
    """``{code, createdAt, replaces?}`` for a code the user has not confirmed yet."""
    with _lock:
        try:
            doc = json.loads(secret_files.read_private(pending_code_path()).decode("utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("the pending recovery code is unreadable (%s)", type(exc).__name__)
            return None
    if not isinstance(doc, dict) or not isinstance(doc.get("code"), str) or not isinstance(doc.get("createdAt"), str):
        return None
    out: dict[str, Any] = {"code": doc["code"], "createdAt": doc["createdAt"]}
    if ("replaces" in doc and (doc["replaces"] is None or isinstance(doc["replaces"], str))
            and isinstance(doc.get("blob"), dict) and isinstance(doc["blob"].get("nonce"), str)):
        out["replaces"] = doc["replaces"]
        out["blob"] = doc["blob"]
    return out


def confirm_recovery_code(last4: Any) -> bool:
    """The user typed the code's last four characters: erase the pending code
    when they match. False, and nothing erased, when they do not."""
    held = pending_recovery_code()
    if held is None or not isinstance(last4, str):
        return False
    typed = "".join(last4.split()).replace("-", "").upper().translate(_TYPED)
    if not hmac.compare_digest(typed.encode("ascii", "replace"), held["code"][-GROUP:].encode("ascii")):
        return False
    drop_pending_code()
    return True


def drop_pending_code() -> None:
    with _lock:
        pending_code_path().unlink(missing_ok=True)
