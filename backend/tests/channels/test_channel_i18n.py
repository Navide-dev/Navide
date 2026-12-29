"""Every chat-side text table has every Navide UI language, with the same keys and
placeholders as zh-TW (the authored original)."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

import pytest

from agent_team_backend import prompt_skills as ps
from agent_team_backend.channels import (
    account_menu, cli_menu, held, inbound, media, mirror, model_menu, notice_text, notices, quick_menu, relay, resend, status_card,
    sync_menu, telegram, wake,
)

_SEED = ps.load_seed()
TABLES: dict[str, dict[str, dict[str, str]]] = {
    "held": held.STRINGS,
    "inbound": inbound.STRINGS,
    "wake": wake.STRINGS,
    "quick_menu": quick_menu.STRINGS,
    "model_menu": model_menu.STRINGS,
    "account_menu": account_menu.STRINGS,
    "cli_menu": cli_menu.STRINGS,
    "media": media.STRINGS,
    "mirror": mirror.STRINGS,
    "status_card": status_card.STRINGS,
    "notices": notices.STRINGS,
    "notice_text": notice_text.STRINGS,
    "relay": relay.STRINGS,
    "resend": resend.STRINGS,
    "sync_menu": sync_menu.STRINGS,
    "telegram": telegram.BOT_COMMAND_DESCRIPTIONS,
    "telegram_errors": telegram.ERROR_STRINGS,
    "seed": {lang: {"name": _SEED["name"][lang], "description": _SEED["description"][lang]}
             for lang in _SEED["name"]},
}
_PLACEHOLDER = re.compile(r"\{[^}]*\}")


def _placeholders(text: str) -> list[str]:
    return sorted(_PLACEHOLDER.findall(text))


# The same check as frenchPunctuationProblems in plugin-ui's glossary.test.ts: a
# word-final : ; ? ! takes a no-break space before it.
def _french_punctuation_problems(text: str) -> list[str]:
    body = re.sub(r"`[^`]*`", " ", text)
    body = _PLACEHOLDER.sub(" ", body)
    body = re.sub(r"\b[a-z][a-z0-9+.-]*://\S+", " ", body, flags=re.I)
    body = re.sub(r"[^\s<>\u0080-￿]*[/\\][^\s<>\u0080-￿]*", " ", body)
    return [m.group(0) for m in re.finditer(r"[^\W_] ?([:;?!])(?=\s|$)", body)]


@pytest.mark.parametrize("name", sorted(TABLES))
def test_every_language_has_every_key_with_a_value(name: str) -> None:
    table = TABLES[name]
    assert set(table) == set(ps.LANGUAGES)
    keys = set(table["zh-TW"])
    for lang in ps.LANGUAGES:
        assert set(table[lang]) == keys, lang
        empty = [k for k, v in table[lang].items() if not v.strip()]
        assert empty == [], f"{name} {lang}: {empty}"


@pytest.mark.parametrize("name", sorted(TABLES))
def test_placeholders_match_the_original(name: str) -> None:
    table = TABLES[name]
    wrong = [f"{lang} {key}" for lang in ps.LANGUAGES for key, text in table[lang].items()
             if _placeholders(text) != _placeholders(table["zh-TW"][key])]
    assert wrong == []


@pytest.mark.parametrize("name", sorted(TABLES))
def test_french_puts_a_no_break_space_before_high_punctuation(name: str) -> None:
    problems = [f"{key}: {hit!r}" for key, text in TABLES[name]["fr-FR"].items()
                for hit in _french_punctuation_problems(text)]
    assert problems == []


@pytest.mark.parametrize("name", sorted(TABLES))
def test_vietnamese_is_nfc(name: str) -> None:
    assert [k for k, v in TABLES[name]["vi-VN"].items() if v != unicodedata.normalize("NFC", v)] == []


def test_french_check_matches_the_renderer_rule() -> None:
    assert _french_punctuation_problems("Supprimer ? Oui ! Note : ok") == []
    assert _french_punctuation_problems("Supprimer ? Oui!") == ["r ?", "i!"]
    assert _french_punctuation_problems("Erreur: {error}") == ["r:"]
    assert _french_punctuation_problems("{count}? voir https://navide.dev/a?b=1 et `a: b` à 10:30") == []


def test_each_language_renders_with_its_own_text() -> None:
    for lang in ps.LANGUAGES:
        assert wake.text(lang, "button") == wake.STRINGS[lang]["button"]
        assert quick_menu.text(lang, "mcp_on") == quick_menu.STRINGS[lang]["mcp_on"]
    # A turn typed at the computer is named in the chat's language, a chat sender as is.
    assert mirror.result_text(mirror.SRC_LOCAL, "x", lang="en-US") == "✅ Done · 🖥 Computer\nx"
    assert mirror.result_text("💬 alice", "x", lang="ja-JP") == "✅ 完了 · 💬 alice\nx"
    assert mirror.status_word("awaiting", "en-US") == "⚠️ Awaiting confirmation"
    assert mirror.source_chat("", "ja-JP") == "💬 チャット"
    # An error keeps the English original it can be looked up and matched by.
    for lang in ps.LANGUAGES:
        assert "(the chat is not a forum)" in telegram.error_text(lang, "not_forum")
    # An unknown language still falls back to zh-TW.
    assert wake.text("it-IT", "button") == wake.STRINGS["zh-TW"]["button"]
    assert ps.language({"agent-team:language": "it-IT"}) == "zh-TW"


@pytest.mark.parametrize("lang", ps.LANGUAGES)
def test_a_key_agents_may_not_use_is_explained_in_every_language(lang: str) -> None:
    """A chat answer with no text in its language is an error, so the chat gets
    no answer at all. Each sentence, and the one of the window's CLI swap,
    names the switch as that language's settings page does."""
    locales = Path(__file__).resolve().parents[3] / "src" / "renderer" / "src" / "i18n" / "locales"
    window = json.loads((locales / f"{lang}.json").read_text(encoding="utf-8"))
    switch = window["settings"]["accounts"]["api-keys"]["detail"]["allow-agents"]
    refused = {"ok": False, "code": "agents-not-allowed"}

    assert switch in window["commander"]["swap"]["key-not-allowed"]
    assert "{agent}" in window["commander"]["swap"]["key-not-allowed"]
    assert switch in wake.outcome_text(lang, refused)
    assert switch in wake.outcome_text(lang, {**refused, "fresh": True})
    assert wake.outcome_text(lang, refused) != wake.outcome_text(lang, {**refused, "fresh": True})
