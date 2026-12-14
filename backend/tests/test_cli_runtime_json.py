"""Python's half of the JSON dialect the Rust runtime sorts.

``native/navide-cli-runtime/src/pyjson.rs`` decides, for a text its own parser
rejects, whether main's ``json.loads`` may read it (then the call is Python's)
or rejects it too (then the text is skipped as main skips it). Its cases live
in ``native/navide-cli-runtime/tests/json_dialect.json``; the crate holds the
runtime's answer to them, and this file holds the claims they make about
Python to Python itself, so neither side can drift alone. The base64 cases
below do the same for the decoder main's image store calls.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from pathlib import Path

import pytest

from agent_team_backend import rich_images

CASES_FILE = Path(__file__).resolve().parents[2] / "native" / "navide-cli-runtime" / "tests" / "json_dialect.json"
CASES = json.loads(CASES_FILE.read_text(encoding="utf-8"))

#: ``NAVIDE_CASES_WRITE=1`` rewrites what the case files record from Python
#: (a case's ``str``; the base64 table's answers) instead of checking it.
WRITE = os.environ.get("NAVIDE_CASES_WRITE") == "1"


def _write_cases(path: Path, cases: list[dict]) -> None:
    path.write_text("[\n" + ",\n".join("  " + json.dumps(case) for case in cases) + "\n]\n", encoding="utf-8")


def _py_str(value: object) -> str | None:
    """main's ``str(value or "")``; ``None`` where that is the ``repr`` of a
    dict or a list, which the runtime declines to write."""
    if isinstance(value, (dict, list)) and value:
        return None
    return str(value or "")


def _shown(case: dict) -> dict:
    """What main shows of a case's value: ``str()`` (an id, a name) and
    ``json.dumps(indent=2, ensure_ascii=False)`` (a tool's input)."""
    value = json.loads(case["text"])
    return {**case, "str": _py_str(value), "dumps": json.dumps(value, ensure_ascii=False, indent=2)}


def test_the_dialect_cases_record_what_python_shows() -> None:
    """A case the runtime reads records what main shows of its value; the
    crate holds ``py_str`` and ``pyjson::dumps`` to it."""
    recorded = [_shown(case) if case["expect"] == "rust" and "text" in case else case for case in CASES]
    if WRITE:
        _write_cases(CASES_FILE, recorded)
    assert recorded == json.loads(CASES_FILE.read_text(encoding="utf-8"))
    shown = [case["str"] for case in recorded if "str" in case]
    assert None in shown and "True" in shown and "1e+22" in shown


def _python_accepts(text: str | bytes) -> bool:
    try:
        json.loads(text)
    except ValueError:  # JSONDecodeError, and UnicodeDecodeError for bytes
        return False
    return True


def _payload(case: dict) -> str | bytes:
    """A case is a ``text`` or, for what ``json.loads(bytes)`` detects, a ``hex`` byte string."""
    return bytes.fromhex(case["hex"]) if "hex" in case else case["text"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: repr(_payload(case))[:48])
def test_python_does_what_the_case_says(case: dict) -> None:
    assert _python_accepts(_payload(case)) == case["python_accepts"]


def test_no_text_python_reads_is_ever_sorted_as_rejected() -> None:
    """The one direction that loses records: a text Python reads that the runtime skips."""
    lost = [_payload(case) for case in CASES if case["python_accepts"] and case["expect"] == "rejected"]
    assert lost == []


def test_the_cases_cover_each_extension_python_has() -> None:
    python_only = [
        case["text"] for case in CASES if "text" in case and case["expect"] == "python" and case["python_accepts"]
    ]
    joined = "\n".join(python_only)
    for needle in ("\\ud83d", "NaN", "Infinity", "1e999"):
        assert needle in joined, needle
    assert any(len(text) > 300 for text in python_only), "an integer of more than 300 digits"


def _ints(value: object) -> list[int]:
    if isinstance(value, bool):
        return []
    if isinstance(value, int):
        return [value]
    if isinstance(value, dict):
        return [i for item in value.values() for i in _ints(item)]
    if isinstance(value, list):
        return [i for item in value for i in _ints(item)]
    return []


def test_an_integer_the_runtimes_parser_holds_as_a_float_is_pythons() -> None:
    """``serde_json`` holds an integer outside ``i64``/``u64`` as a float, and
    ``-0`` as ``-0.0``; Python reads both as an ``int``. A case the runtime
    reads must hold no such integer, and the cases must have one of each."""
    in_range = range(-(2**63), 2**64)
    for case in CASES:
        if "text" in case and case["expect"] == "rust":
            assert all(i in in_range for i in _ints(json.loads(case["text"]))), case["text"]
    python_ints = [i for case in CASES if "text" in case and case["expect"] == "python" and case["python_accepts"]
                   for i in _ints(json.loads(case["text"]))]
    assert 2**64 in python_ints and -(2**63) - 1 in python_ints
    assert any(case.get("text") == "-0" and case["expect"] == "python" for case in CASES)


def test_the_cases_cover_each_way_json_loads_detects_an_encoding_in_bytes() -> None:
    byte_cases = [bytes.fromhex(case["hex"]) for case in CASES if "hex" in case and case["python_accepts"]]
    assert any(raw.startswith(b"\xef\xbb\xbf") for raw in byte_cases), "UTF-8 BOM"
    assert any(raw.startswith((b"\xff\xfe", b"\xfe\xff")) for raw in byte_cases), "UTF-16 BOM"
    assert any(b"\x00" in raw[:4] and not raw.startswith((b"\xff\xfe", b"\xfe\xff")) for raw in byte_cases), "NUL"


def test_nesting_is_python_only_between_128_levels_and_its_own_limit() -> None:
    """The depth cases are built, not typed: `pyjson`'s unit test builds the same texts."""
    nested = lambda depth: '{"n":' + "[" * depth + "]" * depth + "}"  # noqa: E731
    assert _python_accepts(nested(100))
    assert _python_accepts(nested(200))
    # Where it gives up depends on the interpreter's version and the stack it
    # is called from: `pyjson` hands everything past 900 levels over either way.
    with pytest.raises(RecursionError):
        json.loads(nested(200_000))
    assert not _python_accepts("[" * 200 + "]" * 199)


# ---- int(), float() and str.strip() of a record's text ----------------------
#
# ``native/navide-cli-runtime/src/expr.rs`` reads a token count as main's
# ``max(0, int(v))`` and strips as ``str.strip()``. ``tests/python_text_cases.json``
# records what Python answers for each text below (``int`` and ``float``; the
# crate reads no ``float`` today) and which code points ``str.isspace()``
# holds; the crate holds its helpers to it.

TEXT_CASES_FILE = Path(__file__).resolve().parents[2] / "native" / "navide-cli-runtime" / "tests" / "python_text_cases.json"

NUMBER_TEXTS = [
    "12", " 12 ", "+5", "-7", "-0", "007", "", " ", "+", "-", "abc", "1 2", "0x10", "1e3", "1.5", " 1.5 ", ".5", "1.",
    "1_000", "-1_0", "_1", "1_", "1__0", "+_1", "1_0.5", "1._5", " 12 ", "\x1c7\x1f", "٣", "１２",
    "9223372036854775807", "9223372036854775808", "-9223372036854775808", "-9223372036854775809",
    "99999999999999999999", "inf", "-Infinity", "INF", "nan", "NaN", "+nan", "-nan", "1e400", "-1e400", "1e-400",
    "7778832.333359063409924", "é",
]


def _int_or_none(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def _float_or_none(text: str) -> str | None:
    try:
        return repr(float(text))
    except ValueError:
        return None


def test_the_text_cases_record_what_python_answers() -> None:
    recorded = {
        "isspace": [code for code in range(0x110000) if chr(code).isspace()],
        "numbers": [{"text": text, "int": _int_or_none(text), "float": _float_or_none(text)} for text in NUMBER_TEXTS],
    }
    if WRITE:
        TEXT_CASES_FILE.write_text(json.dumps(recorded) + "\n", encoding="utf-8")
    assert recorded == json.loads(TEXT_CASES_FILE.read_text(encoding="utf-8"))


# ---- base64: what main's image store decodes --------------------------------
#
# ``native/navide-cli-runtime/src/base64.rs`` decodes an inline image as
# ``rich_images.store_inline`` does; its cases live in
# ``native/navide-cli-runtime/tests/base64_cases.json``, each with the bytes
# Python's decoder returns (``hex``) or ``null`` where it raises. The texts are
# the edge cases below, which between them reach every branch of the decoder;
# the RFC 4648 vectors are ``base64.rs``'s own test. ``NAVIDE_CASES_WRITE=1``
# records Python's answers into the file.

BASE64_CASES_FILE = Path(__file__).resolve().parents[2] / "native" / "navide-cli-runtime" / "tests" / "base64_cases.json"
BASE64_CASES = json.loads(BASE64_CASES_FILE.read_text(encoding="utf-8"))

BASE64_EDGES = [
    "", "YQ==", "YWI=", "YWJj", "YWJjZA==", "AAAA", "+/+/", "YR==", "YWJ=", "YQ", "YQ=", "YQ===", "Y", "Y===",
    "YWJjY", "YWJjYQ", "=YQ==", "====", "=", "YWJj=", "YWJj====", "YQ==YQ==", "YW=j", "YQ=a=", "YW Jj", "YWJj\n",
    "YWJj\r\n", " YWJj", "YWI-", "YWI_", "YWJj\u0000", "YWJjé", "YWJｊ", "YQ==\n", "YWJ", "A===", "YWJjYQ=",
]


def _store_decodes(text: str) -> str | None:
    """The decode in ``rich_images.store_inline``, with the errors it catches."""
    try:
        return base64.b64decode(text, validate=True).hex()
    except (binascii.Error, ValueError):
        return None


def test_python_decodes_each_base64_case_as_it_says() -> None:
    recorded = [{"text": text, "hex": _store_decodes(text)} for text in BASE64_EDGES]
    if WRITE:
        BASE64_CASES_FILE.write_text(
            "[\n" + ",\n".join(" " + json.dumps(case, ensure_ascii=False) for case in recorded) + "\n]\n",
            encoding="utf-8")
    assert recorded == json.loads(BASE64_CASES_FILE.read_text(encoding="utf-8"))


def test_main_stores_an_inline_image_exactly_when_the_table_says_it_decodes() -> None:
    """The table means something only while main's store decodes as it says:
    through ``rich_images.store_inline`` itself, each case is stored, with
    the bytes the table records, exactly when it decodes to something (an
    empty decode is no image)."""
    wrong = []
    for case in BASE64_CASES:
        path = rich_images.store_inline("image/png", case["text"])
        if bool(path) != bool(case["hex"]) or (path and Path(path).read_bytes().hex() != case["hex"]):
            wrong.append(case["text"])
    assert wrong == []
    assert any(case["hex"] for case in BASE64_CASES) and any(case["hex"] is None for case in BASE64_CASES)
