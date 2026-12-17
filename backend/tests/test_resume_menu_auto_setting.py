"""agentTeam.resumeMenuAuto (12-17): how a pane woken automatically answers Claude Code's
resume menu. The window acts on it; here, that it is a setting like its resume siblings,
asking by default, in every language the change gate speaks."""

from __future__ import annotations

import json
from pathlib import Path

from agent_team_backend import settings_registry as reg

KEY = "agentTeam.resumeMenuAuto"
LOCALES = Path(reg.__file__).parent / "change_gate_locales"


def test_it_is_a_resume_setting_that_asks_by_default() -> None:
    spec = next(s for s in reg.specs() if s.key == KEY)
    assert (spec.category, spec.tier, spec.type, spec.default) == ("resume", "b", "enum", "ask")
    assert spec.enum == ("ask", "summary", "full")
    assert spec.label_key == "settings.appearance.resume-menu-auto"


def test_its_name_and_values_are_in_every_language() -> None:
    for path in LOCALES.glob("*.json"):
        words = json.loads(path.read_text(encoding="utf-8"))["settings_registry"]
        assert words["NAMES"][KEY], path.name
        assert set(words["ENUM_WORDS"][KEY]) == {"ask", "summary", "full"}, path.name


def test_the_window_has_its_words_in_every_language() -> None:
    root = Path(reg.__file__).parents[2] / "src" / "renderer" / "src" / "i18n" / "locales"
    for path in root.glob("*.json"):
        appearance = json.loads(path.read_text(encoding="utf-8"))["settings"]["appearance"]
        for suffix in ("", "-hint", "-ask", "-summary", "-full"):
            assert appearance.get(f"resume-menu-auto{suffix}"), (path.name, suffix)
