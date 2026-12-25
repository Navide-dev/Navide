"""Tool descriptions compared without their indentation.

Python 3.13 strips the common indentation from docstrings at compile time and
3.12 keeps it, so a tool described by its docstring has other leading spaces
on each. The pins and baselines of the MCP tool list compare the words.
"""

from __future__ import annotations

from typing import Any


def unindented(text: str) -> str:
    """``text`` with the leading whitespace of every line removed."""
    return "\n".join(line.lstrip() for line in text.split("\n"))


def without_indentation(value: Any) -> Any:
    """A copy of JSON data with every ``description`` text unindented."""
    if isinstance(value, dict):
        return {
            key: unindented(item) if key == "description" and isinstance(item, str) else without_indentation(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [without_indentation(item) for item in value]
    return value
