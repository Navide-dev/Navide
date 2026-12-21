"""mobile_mask against the shared vectors (apps/docs/mobile/vectors/mobile-mask-v1.json)."""

from __future__ import annotations

import importlib.util
import json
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



def test_masking_can_lengthen_short_values():
    # Plan 5.1 assumed masking never lengthens text; a 4-character value is
    # 4 bytes and the mask 18, so limits are measured after masking.
    assert len(mobile_mask.mask_secrets("pwd=abcd").encode()) > len(b"pwd=abcd")


@pytest.mark.parametrize("case", DATA["cutCases"], ids=lambda c: c["name"])
def test_mask_then_cut(case):
    cut = mobile_mask.mask_and_cut_utf16 if case["unit"] == "utf16" else mobile_mask.mask_and_cut_utf8
    assert cut(case["input"], case["limit"]) == case["output"]
