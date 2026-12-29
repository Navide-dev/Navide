"""mobile_mask against the shared vectors (apps/docs/mobile/vectors/mobile-mask-v1.json)."""

from __future__ import annotations

import importlib.util
import json
import random
import re
from pathlib import Path

import pytest

from agent_team_backend import mobile_mask

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "apps" / "docs" / "mobile" / "vectors" / "mobile-mask-v1.json"
DATA = json.loads(VECTORS.read_text(encoding="utf-8"))


def _generator():
    spec = importlib.util.spec_from_file_location(
        "gen_mobile_mask_vectors", ROOT / "backend" / "scripts" / "gen_mobile_mask_vectors.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_file_is_what_the_generator_writes():
    assert VECTORS.read_text(encoding="utf-8") == _generator().render()


def test_mask_matches_the_relay():
    assert DATA["mask"] == mobile_mask.MASK


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda c: c["name"])
def test_case(case):
    assert mobile_mask.mask_secrets(case["input"]) == case["output"]



#: "name = value" as the relay writes it; mobile_mask writes it another way.
AS_THE_RELAY = re.compile(
    r"\b([A-Za-z0-9_.-]*(?:api[_-]?key|secret|token|passw(?:or)?d|pwd|private[_-]?key|access[_-]?key)"
    rf"[A-Za-z0-9_.-]*)({mobile_mask._S}*[:=]{mobile_mask._S}*[\"']?)([^{mobile_mask._JS_SPACE}\"'&,;•]{{4,}})",
    re.ASCII | re.IGNORECASE)
PIECES = ["token", "Secret", "pwd", "password", "passwd", "api_key", "apikey", "api", "key", "private-key", "ACCESS_KEY", "access",
          "-", "--", ".", "_", "=", ":", " ", "  ", "\n", "\u3000", "\ufeff", "\x85", '"', "'", "&", ",", ";", "/", "\\", "a", "abc", "abcd", "9",
          "Bearer ", "basic", "\u4e2d", "\u5bc6\u78bc", "\U0001f600", "•", mobile_mask.MASK]


def test_a_name_and_its_value_are_masked_as_the_relay_does(monkeypatch):
    chance = random.Random(260)
    texts = [case["input"] for case in DATA["cases"] + DATA["cutCases"]]
    texts += ["".join(chance.choices(PIECES, k=chance.randint(1, 14))) for _ in range(20_000)]
    here = [mobile_mask.mask_secrets(text) for text in texts]
    [at] = [n for n, pattern in enumerate(mobile_mask.PATTERNS) if "passw" in pattern.pattern]
    monkeypatch.setattr(mobile_mask, "PATTERNS", (*mobile_mask.PATTERNS[:at], AS_THE_RELAY, *mobile_mask.PATTERNS[at + 1:]))
    assert [text for text, said in zip(texts, here) if mobile_mask.mask_secrets(text) != said] == []
    assert sum(text != said for text, said in zip(texts, here)) > 1_000  # and enough of them had something to mask


def test_masking_can_lengthen_short_values():
    # Plan 5.1 assumed masking never lengthens text; a 4-character value is
    # 4 bytes and the mask 18, so limits are measured after masking.
    assert len(mobile_mask.mask_secrets("pwd=abcd").encode()) > len(b"pwd=abcd")


@pytest.mark.parametrize("case", DATA["cutCases"], ids=lambda c: c["name"])
def test_mask_then_cut(case):
    cut = mobile_mask.mask_and_cut_utf16 if case["unit"] == "utf16" else mobile_mask.mask_and_cut_utf8
    assert cut(case["input"], case["limit"]) == case["output"]
