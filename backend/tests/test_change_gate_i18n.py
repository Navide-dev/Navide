"""The confirmation card in every App language: each change_gate_locales file
words everything the English side does, with the same placeholders."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

import pytest

from agent_team_backend import change_gate_text as cgt
from agent_team_backend import prompt_skills as ps
from agent_team_backend import settings_registry

NEW = [code for code in cgt.LOCALES if code not in ("zh-TW", "en")]
REFERENCE = cgt.locale_reference()
FILES = {code: json.loads((cgt._LOCALE_DIR / f"{code}.json").read_text(encoding="utf-8")) for code in NEW}
_PLACEHOLDER = re.compile(r"\{[^}]*\}")
#: Names that stay as they are in every language.
KEEP_TOKENS = ("Navide Cloud", "Navide", "Guard", "YOLO", "MCP", "CLI", "CLIs", "URL", "Webhook", "GitHub",
               "Pipeline", "SKILL.md", "Claude Code", "Claude", "Git", "ID", "Plans", "Beta", "DM", "API",
               "MB", "ms", "min", "h", "s", "agent", "agents", "token", "tokens", "issue", "Host")


def _flat(value, path=()):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _flat(v, (*path, str(k)))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _flat(v, (*path, i))
    else:
        yield path, value


EN = dict(_flat(REFERENCE))
#: Each locale's own skeleton: a counted title phrase has that locale's plural forms.
EN_OF = {code: dict(_flat(cgt.locale_reference(code))) for code in NEW}


def _placeholders(text: str) -> list[str]:
    return sorted(_PLACEHOLDER.findall(text))


# The same check as test_channel_i18n (frenchPunctuationProblems in plugin-ui).
def _french_punctuation_problems(text: str) -> list[str]:
    body = re.sub(r"`[^`]*`", " ", text)
    body = _PLACEHOLDER.sub(" ", body)
    body = re.sub(r"\b[a-z][a-z0-9+.-]*://\S+", " ", body, flags=re.I)
    body = re.sub(r"[^\s<>\u0080-￿]*[/\\][^\s<>\u0080-￿]*", " ", body)
    return [m.group(0) for m in re.finditer(r"[^\W_] ?([:;?!])(?=\s|$)", body)]


#: Words a language writes exactly as English does, each used the same way in
#: that language's App UI file (src/renderer/src/i18n/locales/<code>.json) —
#: not untranslated leftovers.
SAME_IN_LANGUAGE = {
    "de-DE": ("Chat", "Prompts", "Skills", "Namespace", "Text", "Version"),
    "es-ES": ("Chat", "Prompts", "Skills", "Manual", "No", "no"),
    "fr-FR": ("Skills", "skill"),
    "pt-BR": ("Chat", "chat", "Skills", "skill", "Namespace", "Manual"),
}


def _neutral(text: str, code: str = "") -> bool:
    body = _PLACEHOLDER.sub(" ", text)
    for token in sorted((*KEEP_TOKENS, *SAME_IN_LANGUAGE.get(code, ())), key=len, reverse=True):
        body = re.sub(rf"(?<![\w]){re.escape(token)}(?![\w])", " ", body)
    return not any(ch.isalpha() for ch in body)


def test_the_card_languages_are_the_app_languages() -> None:
    assert {"en-US" if c == "en" else c for c in cgt.LOCALES} == set(ps.LANGUAGES)
    shipped = {p.stem for p in Path(cgt._LOCALE_DIR).glob("*.json")}
    assert shipped == set(NEW)


def test_every_table_worded_per_language_is_in_the_locale_files() -> None:
    by_language = {n for n, v in vars(cgt).items() if isinstance(v, dict) and "zh-TW" in v}
    by_kind = {n for n, v in vars(cgt).items() if isinstance(v, dict) and v and "zh-TW" not in v
               and all(isinstance(x, dict) and "zh-TW" in x for x in v.values())}
    assert by_language <= set(cgt._LANGUAGE_FIRST)
    assert by_kind == set(cgt._KIND_FIRST) | {"_ASKS"}
    assert set(REFERENCE) == set(cgt._LANGUAGE_FIRST) | set(cgt._KIND_FIRST) | {"_ASKS", "settings_registry"}


@pytest.mark.parametrize("code", NEW)
def test_every_key_of_the_english_side_and_nothing_more(code: str) -> None:
    given = dict(_flat(FILES[code]))
    EN = EN_OF[code]
    assert sorted(map(str, set(EN) - set(given))) == []
    assert sorted(map(str, set(given) - set(EN))) == []
    wrong_type = [p for p, v in EN.items() if type(given[p]) is not type(v)]
    assert wrong_type == []
    empty = [p for p, v in EN.items() if isinstance(v, str) and v and not given[p].strip()]
    assert empty == []


@pytest.mark.parametrize("code", NEW)
def test_placeholders_match_the_english_text(code: str) -> None:
    given = dict(_flat(FILES[code]))
    wrong = [p for p, v in EN_OF[code].items() if isinstance(v, str) and _placeholders(given[p]) != _placeholders(v)]
    assert wrong == []


def test_french_puts_a_no_break_space_before_high_punctuation() -> None:
    # Only what is translated: an English placeholder value is not French yet.
    problems = [f"{p}: {hit!r}" for p, v in _flat(FILES["fr-FR"]) if isinstance(v, str) and v != EN_OF["fr-FR"][p]
                for hit in _french_punctuation_problems(v)]
    assert problems == []


def test_vietnamese_is_nfc() -> None:
    assert [p for p, v in _flat(FILES["vi-VN"]) if isinstance(v, str) and v != unicodedata.normalize("NFC", v)] == []


@pytest.mark.parametrize("code", NEW)
def test_every_value_is_translated_from_english(code: str) -> None:
    """Fails until the translations land: a value still the English one,
    unless it is only placeholders, punctuation and names kept in every
    language (Guard, YOLO, MCP, Navide, ...)."""
    same = [p for p, v in _flat(FILES[code]) if isinstance(v, str) and v == EN_OF[code][p] and v and not _neutral(v, code)]
    assert same == [], f"{code}: {len(same)} values are still English, e.g. {same[:5]}"


def test_neutral_values_may_stay_english() -> None:
    assert _neutral("CLI: {v}") and _neutral("Guard") and _neutral("{v} ({h})") and _neutral("{n} MB")
    assert not _neutral("Done") and not _neutral("Reason: {reason}")


@pytest.mark.parametrize(("given", "code"), [
    ("zh-TW", "zh-TW"), ("zh-HK", "zh-TW"), ("zh-MO", "zh-TW"), ("zh-Hant", "zh-TW"), ("zh-Hant-TW", "zh-TW"),
    ("zh_TW", "zh-TW"), ("zh-CN", "zh-CN"), ("zh-SG", "zh-CN"), ("zh-Hans", "zh-CN"), ("zh", "zh-CN"),
    ("en-US", "en"), ("en", "en"), ("en-GB", "en"), ("ja-JP", "ja-JP"), ("ja", "ja-JP"), ("ko-KR", "ko-KR"),
    ("de-DE", "de-DE"), ("de-AT", "de-DE"), ("fr-FR", "fr-FR"), ("fr-CA", "fr-FR"), ("es-ES", "es-ES"),
    ("es-MX", "es-ES"), ("pt-BR", "pt-BR"), ("pt-PT", "pt-BR"), ("ru-RU", "ru-RU"), ("vi-VN", "vi-VN"),
    ("", "en"), (None, "en"), ("it-IT", "en"), ("xx", "en"),
])
def test_lang_maps_a_locale_to_its_card_language(given: str, code: str) -> None:
    assert cgt._lang(given) == code
    assert cgt._lang(cgt._lang(given)) == code


@pytest.mark.parametrize("code", cgt.LOCALES)
def test_ask_line_words_every_kind_in_every_language(code: str) -> None:
    for kind in cgt._ASKS:
        for n, also in ((1, ()), (3, ()), (1, (("plan.unpin", 2),))):
            line = cgt.ask_line(kind, n, "lead", code, also, of="Claude Code")
            assert line and "lead" in line and "{" not in line, (code, kind, line)


def test_a_new_language_puts_its_title_together_from_its_phrases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(cgt._ASK_WRAP, "de-DE", {"title": "{subject} möchte {phrases}. Ausführen?",
                                                 "sep": ", ", "last": " und "})
    monkeypatch.setitem(cgt._ASKS["plan.pin"], "de-DE", ("einen Plan anheften", "{n} Pläne anheften", "Anheften:"))
    monkeypatch.setitem(cgt._ASKS["plan.unpin"], "de-DE", ("einen Plan lösen", "{n} Pläne lösen", "Lösen:"))
    assert cgt.ask_line("plan.pin", 1, "lead", "de-DE") == "lead möchte einen Plan anheften. Ausführen?"
    assert cgt.ask_line("plan.pin", 4, "lead", "de") == "lead möchte 4 Pläne anheften. Ausführen?"
    assert (cgt.ask_line("plan.pin", 2, "", "de-DE", [("plan.unpin", 1)])
            == f"{cgt._NAMES['de-DE']['outside']} möchte 2 Pläne anheften und 1 Pläne lösen. Ausführen?")
    card = cgt.window_card({"kind": "plan.pin", "requester": {"pane_name": "lead"},
                            "items": [{"id": "a", "label": "A", "detail": {"pinned": True}},
                                      {"id": "b", "label": "B", "detail": {"pinned": False}}]}, "de-DE")
    assert [item["group"] for item in card["items"]] == ["Anheften:", "Lösen:"]


def test_cjk_spacing_puts_a_space_where_latin_meets_cjk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(cgt._GRAMMAR["zh-CN"], "cjk_spacing", True)
    monkeypatch.setitem(cgt._ASK_WRAP, "zh-CN", {"title": "{subject}想{phrases}，要执行吗？", "sep": "、", "last": "和"})
    monkeypatch.setitem(cgt._ASKS["scheduler.remove"], "zh-CN", ("删除排程", "删除{n}个排程", ""))
    monkeypatch.setitem(cgt._ASKS["account.reorder"], "zh-CN", ("调整{of}账号顺序", "调整{of}账号顺序", ""))
    assert cgt.ask_line("scheduler.remove", 3, "lead", "zh-CN") == "lead 想删除 3 个排程，要执行吗？"
    assert cgt.ask_line("scheduler.remove", 1, "规划", "zh-CN") == "规划想删除排程，要执行吗？"
    assert cgt.ask_line("account.reorder", 1, "lead", "zh-CN", of="Claude Code") == "lead 想调整 Claude Code 账号顺序，要执行吗？"
    assert cgt.ask_line("account.reorder", 1, "lead", "zh-CN") == "lead 想调整账号顺序，要执行吗？"


def test_resend_words_take_every_language_and_each_hint_names_its_own() -> None:
    for code in cgt.LOCALES:
        word = cgt._STRINGS[code]["resend_word"]
        assert word.casefold() in cgt.RESEND_WORDS
        assert word in cgt._STRINGS[code]["resend_hint"], code
    assert {"重送", "resend"} <= cgt.RESEND_WORDS


def test_a_missing_entry_falls_back_to_english() -> None:
    assert cgt._merge({"a": "A", "b": ("x", "y"), "c": True}, {"a": "Ä", "b": ["x"], "c": "no"}) == \
        {"a": "Ä", "b": ("x", "y"), "c": True}
    assert cgt._merge({"a": "A"}, None) == {"a": "A"}
    assert cgt._merge({True: "On", ("k", False): "x"}, {"true": "An", "k=false": "y"}) == {True: "An", ("k", False): "y"}


def test_settings_are_worded_from_the_locale_file(monkeypatch: pytest.MonkeyPatch) -> None:
    section = {"NAMES": {"agentTeam.yolo": "YOLO-Modus", "agentTeam.cliPermission": "Umgehung"},
               "WORDS": {"true": "An"}, "UNITS": {"minutes": "{n} Min."},
               "GRAMMAR": {"cli_pair": "{base} [{cli}]"}}
    monkeypatch.setitem(cgt.LOCALE_FILES, "de-DE", {"settings_registry": section})
    assert settings_registry.display_name("agentTeam.yolo", "de-DE") == "YOLO-Modus"
    assert settings_registry.display_name("agentTeam.cliPermission.codex", "de-DE") == "Umgehung [codex]"
    assert settings_registry.display_value("agentTeam.yolo", True, "de-DE") == "An"
    # What the file lacks is English.
    assert settings_registry.display_value("agentTeam.yolo", False, "de-DE") == "Off"
    assert settings_registry.display_name("guard.enabled", "de-DE") == "Guard"
    assert set(REFERENCE["settings_registry"]["NAMES"]) == set(settings_registry.NAMES)


def test_zh_tw_and_en_keep_their_words() -> None:
    item = {"label": "x", "detail": {"elsewhere": [["p", "ws"], ["q", ""]], "hidden_args": ["2", "4", "5"],
                                     "env_values": {"A": "***"}, "update_settings": {"autoCheck": True}}}
    zh = cgt._field_lines(dict(item["detail"]), "zh-TW")
    en = cgt._field_lines(dict(item["detail"]), "en")
    assert zh == ["其他工作區的分格：p（ws）、q（不明的工作區）", "環境變數：A=（值不顯示）", "第 2、4、5 個參數的值不顯示",
                  "自動檢查更新：開啟"]
    assert en == ["Panes in another workspace: p (ws), q (an unknown workspace)",
                  "Environment variables: A=(value hidden)", "The values of arguments 2, 4 and 5 are hidden",
                  "Automatically check for updates: On"]
    assert cgt._hidden_args_line(["3"], "en") == "The value of argument 3 is hidden"
    assert cgt._hidden_args_line(["3"], "zh-TW") == "第 3 個參數的值不顯示"
    assert cgt.change_failure_text("x", {"label": "N"}, "", "zh-TW") == "沒能完成變更\n• N\n原因：發生問題，沒有完成"
    assert cgt.change_failure_text("x", {"label": "N"}, "", "en") == \
        "Could not make the change\n• N\nReason: something went wrong, so it wasn’t finished"


def test_plural_forms_follow_cldr() -> None:
    ru = {n: cgt._plural_form("ru-RU", n) for n in (1, 2, 4, 5, 11, 12, 14, 21, 22, 25, 101, 111)}
    assert ru == {1: 0, 2: 1, 4: 1, 5: 2, 11: 2, 12: 2, 14: 2, 21: 0, 22: 1, 25: 2, 101: 0, 111: 2}
    assert [cgt._plural_form("fr-FR", n) for n in (0, 1, 2)] == [0, 0, 1]
    assert [cgt._plural_form("de-DE", n) for n in (0, 1, 2)] == [1, 0, 1]


@pytest.mark.parametrize("code", sorted(cgt.PLURAL_FORMS))
def test_a_counted_title_phrase_takes_the_form_for_its_number(code: str) -> None:
    forms = cgt._ASKS["scheduler.remove"][code][1]
    assert isinstance(forms, tuple) and len(forms) == cgt.PLURAL_FORMS[code]
    for n in (1, 2, 5, 21):
        line = cgt.ask_line("scheduler.remove", 2, "lead", code, also=[("scheduler.remove", n)])
        assert forms[cgt._plural_form(code, n)].format(n=n, of="") in line
