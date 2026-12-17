"""A pane rebuilt under a new id resumes the old pane's Codex session and binds it."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from agent_team_backend import app
from agent_team_backend.cli_vendors.codex import CodexLogReader
from agent_team_backend.log_readers.attribution import Attribution

SID = '12345678-1234-1234-1234-123456789abc'
RESUME = 'rollout-2026-12-17T14-00-00-' + SID


def _attribution(tmp_path: Path) -> Attribution:
    return Attribution([CodexLogReader()], workspaces_path=tmp_path / 'workspaces.json')


def _register(attr: Attribution, pane_id: str, cwd: str) -> None:
    attr.register_pane(pane_id, vendor='codex', cwd=cwd, session_home_id='home-1',
                       defer_baseline=True)


def _bind(attr: Attribution, pane_id: str):
    return attr.bind_confirmed_session(
        vendor='codex', pane_id=pane_id, resume_id=RESUME,
        session_file=f'/sessions/{RESUME}.jsonl', session_id=SID,
    )


def test_rebuilt_pane_binds_the_session_its_closed_predecessor_announced(tmp_path, set_home):
    set_home(tmp_path)
    attr = _attribution(tmp_path)
    cwd = str(tmp_path)
    _register(attr, 'pane-old', cwd)
    assert _bind(attr, 'pane-old') is not None
    attr.unregister_pane('pane-old')  # Rebuild kills the old PTY

    _register(attr, 'pane-new', cwd)
    bound = _bind(attr, 'pane-new')

    assert bound is not None and bound.pane_id == 'pane-new'
    assert attr.pane_for_session(SID)[0] == 'pane-new'
    assert _bind(attr, 'pane-new') is None  # announced once per pane


def test_a_live_pane_still_keeps_its_session_from_a_sibling(tmp_path, set_home):
    set_home(tmp_path)
    attr = _attribution(tmp_path)
    cwd = str(tmp_path)
    _register(attr, 'pane-a', cwd)
    assert _bind(attr, 'pane-a') is not None
    _register(attr, 'pane-b', cwd)

    assert _bind(attr, 'pane-b') is None
    assert attr.pane_for_session(SID)[0] == 'pane-a'


class _Handle:
    def __init__(self) -> None:
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


def test_rebuild_after_the_old_cli_exited_releases_its_grace_claim(tmp_path, set_home, monkeypatch):
    """The old CLI exited, so its claim waits out the unregister grace period.
    The rebuilt pane's register (former id = old pane) releases it at once and
    retries the new pane's pending Codex start."""
    set_home(tmp_path)
    attr = _attribution(tmp_path)
    cwd = str(tmp_path)
    monkeypatch.setattr(app, 'attribution', attr)
    pending = {'pane-old': _Handle()}
    monkeypatch.setattr(app, '_PENDING_UNREGISTERS', dict(pending))
    monkeypatch.setattr(app, '_live_codex_hook_terms', lambda: {
        'launch-new': SimpleNamespace(pane_id='pane-new'),
        'launch-other': SimpleNamespace(pane_id='pane-other'),
    })
    retried: list[str] = []

    async def retry(token: str) -> None:
        retried.append(token)

    monkeypatch.setattr(app, '_retry_codex_session_start', retry)
    _register(attr, 'pane-old', cwd)
    assert _bind(attr, 'pane-old') is not None
    _register(attr, 'pane-new', cwd)
    assert _bind(attr, 'pane-new') is None  # refused while the old claim stands

    released = asyncio.run(app.release_replaced_panes('pane-new', ['pane-old']))

    assert released == ['pane-old']
    assert pending['pane-old'].cancelled
    assert retried == ['launch-new']
    bound = _bind(attr, 'pane-new')
    assert bound is not None and bound.pane_id == 'pane-new'


def test_a_former_id_whose_cli_still_runs_keeps_its_claim(tmp_path, set_home, monkeypatch):
    """A reload or detach re-registers a pane around a CLI that never stopped:
    no release is pending for it, so nothing moves."""
    set_home(tmp_path)
    attr = _attribution(tmp_path)
    monkeypatch.setattr(app, 'attribution', attr)
    monkeypatch.setattr(app, '_PENDING_UNREGISTERS', {})
    _register(attr, 'pane-old', str(tmp_path))
    assert _bind(attr, 'pane-old') is not None

    assert asyncio.run(app.release_replaced_panes('pane-new', ['pane-old'])) == []
    assert attr.pane_for_session(SID)[0] == 'pane-old'
