"""Every sentence table of the backend is in every App language, and none holds
the English sentence in the place of another language's.

Read from the source, not imported: a table added anywhere is seen without
being named here."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

_ROOT = Path(__file__).parents[2]
_SOURCE = _ROOT / "backend/agent_team_backend"
LANGUAGES = {file.stem for file in (_ROOT / "src/renderer/src/i18n/locales").glob("*.json")}

#: Tables that do not have every language, and why.
NOT_EVERY_LANGUAGE = {
    "mobile_settings_lists.py:_LEGACY_LABEL": "names of stored fields; only these three were ever written",
}
#: Sentences that are English in every language, by "file:key", and why.
ENGLISH_ON_PURPOSE: dict[str, str] = {}

_WORDS = 3


def _is_english(text: str, english: str) -> bool:
    """The English text itself, whatever its spaces: French had its no-break
    space put before the colon of an English sentence."""
    if re.sub(r"\s+", "", text).lower() != re.sub(r"\s+", "", english).lower():
        return False
    return len(re.findall(r"[A-Za-z][A-Za-z'’-]*", re.sub(r"\{[^{}]*\}", " ", english))) >= _WORDS


def _entries(node: ast.Dict) -> dict[str, ast.expr]:
    return {key.value: value for key, value in zip(node.keys, node.values)
            if isinstance(key, ast.Constant) and isinstance(key.value, str)}


def _texts(node: ast.expr, path: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield path, node.value
    elif isinstance(node, ast.Dict):
        for key, value in _entries(node).items():
            yield from _texts(value, f"{path}.{key}" if path else key)
    elif isinstance(node, (ast.List, ast.Tuple)):
        for index, value in enumerate(node.elts):
            yield from _texts(value, f"{path}[{index}]")


def _tables(source: str) -> Iterator[tuple[str, dict[str, ast.expr]]]:
    """Each dict keyed by language, with the name it is assigned to."""
    for statement in ast.walk(ast.parse(source)):
        if not isinstance(statement, (ast.Assign, ast.AnnAssign)) or statement.value is None:
            continue
        target = statement.targets[0] if isinstance(statement, ast.Assign) else statement.target
        for node in ast.walk(statement.value):
            if isinstance(node, ast.Dict) and {"en-US", "zh-TW"} <= set(_entries(node)):
                yield ast.unparse(target), _entries(node)


def _problems(name: str, source: str) -> list[str]:
    found = []
    for table, languages in _tables(source):
        missing = LANGUAGES - set(languages)
        if missing and f"{name}:{table}" not in NOT_EVERY_LANGUAGE:
            found.append(f"{name}:{table} has no {', '.join(sorted(missing))}")
        english = dict(_texts(languages["en-US"]))
        for language in sorted(LANGUAGES & set(languages) - {"en-US"}):
            for key, text in _texts(languages[language]):
                where = f"{name}:{key or table}"
                if _is_english(text, english.get(key, "")) and where not in ENGLISH_ON_PURPOSE:
                    found.append(f"{where} is English in {language}")
    return found


_FILES = {file.relative_to(_SOURCE).as_posix(): file.read_text(encoding="utf-8") for file in _SOURCE.rglob("*.py")}


def test_the_tables_are_found() -> None:
    assert len(LANGUAGES) == 11
    with_tables = {name for name, source in _FILES.items() if "zh-TW" in source and any(_tables(source))}
    assert {"channels/notices.py", "review_git.py", "review_project.py"} <= with_tables


def test_every_table_is_in_every_language() -> None:
    problems = [problem for name, source in _FILES.items() if "zh-TW" in source for problem in _problems(name, source)]
    assert problems == [], "\n".join(problems)


@pytest.mark.parametrize("text", ["Not checked yet: {names}.", "Not checked yet : {names}."])
def test_an_english_sentence_or_a_missing_language_is_reported(text: str) -> None:
    others = {language: "x" for language in LANGUAGES - {"en-US", "fr-FR"}}
    table = {"en-US": "Not checked yet: {names}.", **others}
    assert _problems("a.py", f"T = {table | {'fr-FR': text}!r}") == ["a.py:T is English in fr-FR"]
    assert _problems("a.py", f"T = {table!r}") == ["a.py:T has no fr-FR"]
    nested = {language: {"k": value} for language, value in (table | {"fr-FR": text}).items()}
    assert _problems("a.py", f"T: dict = {nested!r}") == ["a.py:k is English in fr-FR"]


def test_the_exceptions_are_still_needed() -> None:
    tables = {f"{name}:{table}" for name, source in _FILES.items() if "zh-TW" in source
              for table, languages in _tables(source) if LANGUAGES - set(languages)}
    assert set(NOT_EVERY_LANGUAGE) <= tables
