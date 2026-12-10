"""The Prompts page's skills (the ∞ button's prompts) as the backend reads them.

The renderer owns editing; the list lives in ui_settings under ``prompt-skills``.
A user who never saved one still has the builtin skill, seeded from
``prompt_skill_seed.json`` — the same file the renderer imports
(src/renderer/src/lib/promptSkillSeed.ts), so the two never drift.
``effective`` follows ``normalizePromptSkills`` in src/renderer/src/lib/promptSkills.ts.
"""

from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Any

SETTING_KEY = "prompt-skills"
LEGACY_PROMPT_KEY = "loop-prompt-text"  # LOOP_PROMPT_SETTING_KEY in loopPrompt.ts
LANGUAGE_KEY = "agent-team:language"  # LANGUAGE_KEY in plugin-ui's i18n
# Every UI locale the renderer recognizes (UI_LOCALES in plugin-ui's uiLocales.ts);
# the bot/channel text has each of them.
LANGUAGES = ("zh-TW", "en-US", "ja-JP", "zh-CN", "ko-KR", "es-ES", "fr-FR", "de-DE", "pt-BR", "ru-RU", "vi-VN")
DEFAULT_LANGUAGE = "zh-TW"  # the renderer's fallbackLocale
# The OS language main hands a starting backend (SYSTEM_LOCALE_ENV in src/main/backend.ts).
SYSTEM_LOCALE_ENV = "NAVIDE_SYSTEM_LOCALE"

_SEED_PATH = Path(__file__).with_name("prompt_skill_seed.json")


@functools.cache
def load_seed() -> dict[str, Any]:
    return json.loads(_SEED_PATH.read_text("utf-8"))


def _system_language(raw: str) -> str:
    """normalizeSystemLocale in plugin-ui's uiLocales.ts: an OS language tag as a UI locale."""
    tag = raw.strip().replace("_", "-")
    if re.match(r"zh-(TW|HK|MO|Hant)(-|$)", tag, re.I):
        return "zh-TW"
    for prefix, code in (("zh", "zh-CN"), ("en", "en-US"), ("ja", "ja-JP"), ("ko", "ko-KR"),
                         ("es", "es-ES"), ("fr", "fr-FR"), ("de", "de-DE"), ("pt", "pt-BR"),
                         ("ru", "ru-RU"), ("vi", "vi-VN")):
        if re.match(rf"{prefix}(-|$)", tag, re.I):
            return code
    return "en-US"


def language(settings: dict[str, Any]) -> str:
    """The user's chosen language; with none chosen, the system's (as the renderer does)."""
    saved = settings.get(LANGUAGE_KEY)
    if saved in LANGUAGES:
        return saved
    system = os.environ.get(SYSTEM_LOCALE_ENV, "").strip()
    if system:
        return _system_language(system)
    return DEFAULT_LANGUAGE


def builtin(settings: dict[str, Any]) -> list[dict[str, Any]]:
    seed = load_seed()
    lang = language(settings)
    legacy = settings.get(LEGACY_PROMPT_KEY)
    return [{
        "id": seed["id"], "name": seed["name"][lang], "icon": seed["icon"],
        "description": seed["description"][lang],
        "prompt": legacy if isinstance(legacy, str) and legacy.strip() else seed["prompt"],
        "resumePrompt": "", "maxTurns": 0, "category": seed["category"],
        "enabled": True, "isDefault": True,
    }]


def _next_id(taken: list[str], name: str) -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "skill"
    if stem not in taken:
        return stem
    n = 2
    while f"{stem}-{n}" in taken:
        n += 1
    return f"{stem}-{n}"


def effective(settings: dict[str, Any]) -> list[dict[str, Any]]:
    """The saved list made valid (unique ids, exactly one default), else the builtin."""
    raw = settings.get(SETTING_KEY)
    if not isinstance(raw, list) or not raw:
        return builtin(settings)
    ids: list[str] = []
    skills: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        prompt = entry.get("prompt") if isinstance(entry.get("prompt"), str) else ""
        if not prompt.strip():
            continue
        name = (entry.get("name") if isinstance(entry.get("name"), str) else "").strip()
        raw_id = (entry.get("id") if isinstance(entry.get("id"), str) else "").strip()
        skill_id = raw_id if raw_id and raw_id not in ids else _next_id(ids, name)
        ids.append(skill_id)
        seed = load_seed()
        if skill_id == seed["id"]:
            # The builtin's untouched seed text follows the language (localizedSeedText).
            lang = language(settings)
            if name in seed["name"].values():
                name = seed["name"][lang]
            if entry.get("description") in seed["description"].values():
                entry = {**entry, "description": seed["description"][lang]}
        skills.append({**entry, "id": skill_id, "name": name or skill_id, "prompt": prompt,
                       "enabled": entry.get("enabled") is not False,
                       "isDefault": entry.get("isDefault") is True})
    if not skills:
        return builtin(settings)
    flagged = next((i for i, s in enumerate(skills) if s["isDefault"] and s["enabled"]), -1)
    chosen = flagged if flagged >= 0 else max(0, next((i for i, s in enumerate(skills) if s["enabled"]), 0))
    return [{**s, "isDefault": i == chosen} for i, s in enumerate(skills)]


def castable(skills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Enabled only, default first (``castablePromptSkills``)."""
    enabled = [s for s in skills if s["enabled"]]
    return sorted(enabled, key=lambda s: not s["isDefault"])
