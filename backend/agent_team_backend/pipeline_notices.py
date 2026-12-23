"""What a pipeline run tells the chats: paused for no progress, waiting at a gate,
finished, stopped, failed. Each card carries the button the window offers for it.

Where it goes: the chats bound to the pane that started the run through
pipeline_start, when there is one and it has a bound chat; otherwise the direct
chats bound to a pane of the run's workspace. None: only the window shows it,
never the main bot's (2026-12-17: only a chat related to the run).
"""

from __future__ import annotations

import logging
import os

from .change_gate_text import clean

log = logging.getLogger(__name__)

#: realpath(workspace) -> the pane that started its run with pipeline_start.
_starters: dict[str, str] = {}


def _key(workspace: str) -> str:
    return os.path.realpath(workspace) if workspace else ""


def note_starter(workspace: str, pane_id: str) -> None:
    """A pane started this workspace's run: its chats hear about the run."""
    if workspace and pane_id:
        _starters[_key(workspace)] = pane_id


def pipeline_name(pipeline_id: str, workspace: str) -> str:
    """The pipeline's own name, else the workspace folder's."""
    from . import app

    try:
        for row in app.stages_store.list_pipelines():
            if row.get("id") == pipeline_id and row.get("name"):
                return clean(row["name"])
    except Exception:  # noqa: BLE001 — a name is only for the notice
        log.debug("pipeline notices: listing pipelines failed", exc_info=True)
    return clean(pipeline_id or os.path.basename(workspace.rstrip("/")) or "?")


async def _send(workspace: str, text: str, buttons: list[tuple[str, str]] | None) -> int:
    from .channels import get_manager

    manager = get_manager()
    if manager is None:
        return 0
    starter = _starters.get(_key(workspace), "")
    if starter:
        sent = await manager._notify_pane_chats(text, starter, "", "", buttons)
        if sent:
            return sent
    return await manager._send_notice(manager._workspace_chats(workspace), text, buttons, "a pipeline notice")


async def _lang() -> str:
    from .channels import get_manager, notice_text

    manager = get_manager()
    return await manager._lang() if manager is not None else notice_text.DEFAULT_LANGUAGE


async def stalled(workspace: str, name: str, step: str) -> None:
    """The window paused a run that kept repeating ``step`` without progress."""
    from .channels import notice_actions, notices

    lang, name, step = await _lang(), clean(name), clean(step)
    buttons = [notice_actions.resume_button(lang, workspace, name)] if workspace else None
    await _send(workspace, notices.text(lang, "pipeline_stalled", name=name, step=step), buttons)


async def gate(workspace: str, name: str, gate_label: str, prompt: str, node_id: str) -> None:
    """The run stopped at a gate and waits for a decision."""
    from .channels import notice_actions, notice_text

    lang, name, gate_label = await _lang(), clean(name), clean(gate_label)
    text = notice_text.text(lang, "pipeline_gate", name=name, gate=gate_label)
    if prompt:
        text += "\n" + notice_text.text(lang, "pipeline_gate_prompt", prompt=clean(prompt, None))
    text += "\n" + notice_text.text(lang, "pipeline_gate_cost")
    await _send(workspace, text, notice_actions.gate_buttons(lang, workspace, name, gate_label, node_id))


async def ended(workspace: str, pipeline_id: str, outcome: str) -> None:
    """``outcome``: completed, aborted or failed. A failed run can carry on from where it stopped."""
    from .channels import notice_actions, notice_text

    try:
        lang = await _lang()
        name = pipeline_name(pipeline_id, workspace)
        buttons = [notice_actions.resume_button(lang, workspace, name)] if outcome == "failed" else None
        await _send(workspace, notice_text.text(lang, f"pipeline_{outcome}", name=name), buttons)
        if outcome == "completed":
            _starters.pop(_key(workspace), None)
    except Exception:  # noqa: BLE001 — a notice never fails the run's own bookkeeping
        log.warning("pipeline notices: the %s notice failed", outcome, exc_info=True)


def _reset_for_tests() -> None:
    _starters.clear()

