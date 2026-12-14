"""Temporary stand-in while testing the committed tree alone."""
from typing import Any

ROW_ACTIONS: tuple[Any, ...] = ()
LABEL_KEYS: list[str] = []


async def rows_for_action(action_id: str, lang: str) -> list[dict[str, Any]]:
    return []
