"""A claude pane that resumes a conversation another of the user's accounts
started gets Claude Code's "This session belongs to another account" dialog:
Claude Code compares the LAST ``session-owner`` record of the transcript with
the login it runs on. Before the pane starts, the spawn appends one record
naming the account it is about to run on, so the resume goes straight in.

Fake ids built at run time, tmp dirs only; no credential is read or written."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from agent_team_backend import claude_session_owner as owner
from agent_team_backend.cli_vendors.claude import encode_claude_cwd

WS = "/Users/someone/work/proj"


def _id() -> str:
    return str(uuid.uuid4())


SID = _id()


def _account(org: str, org_type: str = "claude_max") -> dict:
    return {"accountUuid": _id(), "organizationUuid": org, "organizationType": org_type}


def _owner_row(account: dict, sid: str = SID) -> dict:
    return {
        "type": "session-owner",
        "accountUuid": account["accountUuid"],
        "organizationUuid": account["organizationUuid"],
        "sessionId": sid,
        "via": "login",
    }


def _transcript(projects: Path, rows: list[dict], sid: str = SID) -> Path:
    path = projects / encode_claude_cwd(WS) / f"{sid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = [{"type": "user", "sessionId": sid, "message": {"role": "user", "content": "hi"}}]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows + body), encoding="utf-8")
    return path


def _last_owner(path: Path) -> str:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if r.get("type") == "session-owner"][-1]["accountUuid"]


# ---- the policy: the one place the two user decisions live -----------------


def test_policy_adopts_between_personal_accounts() -> None:
    started, now = _account(_id()), _account(_id())
    assert owner.may_adopt(_owner_row(started), now)


def test_policy_keeps_the_dialog_for_another_team_organization() -> None:
    started = _account(_id())
    team = _account(_id(), "claude_team")
    assert not owner.may_adopt(_owner_row(started), team)


def test_policy_adopts_inside_the_same_team_organization() -> None:
    org = _id()
    assert owner.may_adopt(_owner_row(_account(org, "claude_team")), _account(org, "claude_team"))


def test_policy_keeps_the_dialog_when_the_target_is_unknown() -> None:
    started = _account(_id())
    assert not owner.may_adopt(_owner_row(started), {"accountUuid": _id(), "organizationUuid": _id()})
    assert not owner.may_adopt(_owner_row(started), {})


# ---- adopt_for_resume -------------------------------------------------------


def test_a_resume_owned_by_another_account_is_adopted(tmp_path: Path) -> None:
    """The repro: without the record the resume opens on the dialog."""
    started, now = _account(_id()), _account(_id())
    path = _transcript(tmp_path, [_owner_row(started)])
    adopted = owner.adopt_for_resume(f"claude --resume {SID}", projects_root=tmp_path, identity=now)
    assert adopted == SID
    assert _last_owner(path) == now["accountUuid"]
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert row == {
        "type": "session-owner",
        "accountUuid": now["accountUuid"],
        "organizationUuid": now["organizationUuid"],
        "sessionId": SID,
        "via": "login",
    }


def test_only_one_record_is_appended_and_nothing_else_changes(tmp_path: Path) -> None:
    started, now = _account(_id()), _account(_id())
    path = _transcript(tmp_path, [_owner_row(started)])
    before = path.read_text(encoding="utf-8")
    owner.adopt_for_resume(f"claude --resume {SID}", projects_root=tmp_path, identity=now)
    after = path.read_text(encoding="utf-8")
    assert after.startswith(before)
    assert after[len(before):].count("\n") == 1
    # A second spawn on the same account finds it already the owner.
    assert owner.adopt_for_resume(f"claude --resume {SID}", projects_root=tmp_path, identity=now) == ""
    assert path.read_text(encoding="utf-8") == after


def test_a_transcript_without_a_trailing_newline_stays_valid(tmp_path: Path) -> None:
    started, now = _account(_id()), _account(_id())
    path = _transcript(tmp_path, [_owner_row(started)])
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n"), encoding="utf-8")
    owner.adopt_for_resume(f"claude --resume {SID}", projects_root=tmp_path, identity=now)
    for line in path.read_text(encoding="utf-8").splitlines():
        json.loads(line)
    assert _last_owner(path) == now["accountUuid"]


def test_the_last_record_is_the_one_that_counts(tmp_path: Path) -> None:
    """An earlier record of the target does not help: Claude Code reads the last."""
    started, now = _account(_id()), _account(_id())
    path = _transcript(tmp_path, [_owner_row(now), _owner_row(started)])
    assert owner.adopt_for_resume(f"claude --resume {SID}", projects_root=tmp_path, identity=now) == SID
    assert _last_owner(path) == now["accountUuid"]


def test_already_owned_no_owner_and_fresh_launches_are_untouched(tmp_path: Path) -> None:
    now = _account(_id())
    mine = _transcript(tmp_path, [_owner_row(now)])
    other_sid = _id()
    unowned = _transcript(tmp_path, [], sid=other_sid)
    before = (mine.read_text(encoding="utf-8"), unowned.read_text(encoding="utf-8"))
    assert owner.adopt_for_resume(f"claude --resume {SID}", projects_root=tmp_path, identity=now) == ""
    assert owner.adopt_for_resume(f"claude --resume {other_sid}", projects_root=tmp_path, identity=now) == ""
    assert owner.adopt_for_resume("claude --model opus", projects_root=tmp_path, identity=now) == ""
    assert owner.adopt_for_resume(f"claude --resume {_id()}", projects_root=tmp_path, identity=now) == ""
    assert (mine.read_text(encoding="utf-8"), unowned.read_text(encoding="utf-8")) == before


def test_another_team_organization_keeps_the_dialog(tmp_path: Path) -> None:
    started = _account(_id())
    path = _transcript(tmp_path, [_owner_row(started)])
    before = path.read_text(encoding="utf-8")
    team = _account(_id(), "claude_team")
    assert owner.adopt_for_resume(f"claude --resume {SID}", projects_root=tmp_path, identity=team) == ""
    assert path.read_text(encoding="utf-8") == before


def test_a_wrapped_command_is_read_too(tmp_path: Path) -> None:
    started, now = _account(_id()), _account(_id())
    path = _transcript(tmp_path, [_owner_row(started)])
    command = ["/bin/zsh", "-ilc", f"claude --resume {SID} --model opus"]
    assert owner.adopt_for_resume(command, projects_root=tmp_path, identity=now) == SID
    assert _last_owner(path) == now["accountUuid"]


def test_an_unusual_resume_id_is_left_alone(tmp_path: Path) -> None:
    now = _account(_id())
    assert owner.adopt_for_resume("claude --resume ../../x", projects_root=tmp_path, identity=now) == ""


def test_what_is_not_carried_over_leaves_its_reason_and_no_account(tmp_path: Path, caplog) -> None:
    started, now, team = _account(_id()), _account(_id()), _account(_id(), "claude_team")
    path = _transcript(tmp_path, [_owner_row(started)])
    unowned, gone = _id(), _id()
    _transcript(tmp_path, [], sid=unowned)
    resume = f"claude --resume {SID}"
    before = path.read_text(encoding="utf-8")
    cases = [
        ("command-not-read", "/opt/bin/claude --resume " + SID, now, True),
        ("turned-off", resume, now, False),
        ("no-account-record", resume, None, True),
        ("no-transcript", f"claude --resume {gone}", now, True),
        ("no-owner-record", f"claude --resume {unowned}", now, True),
        ("already-this-account", resume, started, True),
        ("not-allowed", resume, team, True),
    ]
    caplog.set_level("INFO", logger=owner.log.name)
    for why, command, identity, allowed in cases:
        caplog.clear()
        assert owner.adopt_for_resume(command, projects_root=tmp_path, identity=identity, allowed=allowed) == ""
        said = [r.getMessage() for r in caplog.records]
        assert len(said) == 1 and said[0].endswith(f"not carried over: {why}")
        assert not any(value in said[0] for a in (started, now, team) for value in a.values())
        assert not any(sid in said[0] for sid in (SID, unowned, gone))
    assert path.read_text(encoding="utf-8") == before
    caplog.clear()
    assert owner.adopt_for_resume("claude --model opus", projects_root=tmp_path, identity=now) == ""
    assert caplog.records == []


# ---- the spawn seam ---------------------------------------------------------


def _account_vault(tmp_path: Path, identity: dict):
    from tests.test_claude_resume_fallback import _account_vault as make

    vault = make(tmp_path)
    (vault.account_dir_path("p1") / ".claude.json").write_text(
        json.dumps({"oauthAccount": identity}), encoding="utf-8"
    )
    return vault


def test_spawn_on_an_account_dir_adopts_the_resumed_session(tmp_path: Path) -> None:
    from agent_team_backend.ws_handlers import _claude_account_dir_check

    started, now = _account(_id()), _account(_id())
    vault = _account_vault(tmp_path, now)
    path = _transcript(tmp_path / "home" / ".claude" / "projects", [_owner_row(started)])
    command = f"claude --resume {SID}"
    assert _claude_account_dir_check(vault, "p1", command, WS) == (command, "", [])
    assert _last_owner(path) == now["accountUuid"]


def test_spawn_keeps_the_owner_when_the_user_turned_auto_copy_off(tmp_path: Path) -> None:
    from agent_team_backend.ws_handlers import _claude_account_dir_check

    started, now = _account(_id()), _account(_id())
    vault = _account_vault(tmp_path, now)
    path = _transcript(tmp_path / "home" / ".claude" / "projects", [_owner_row(started)])
    _claude_account_dir_check(vault, "p1", f"claude --resume {SID}", WS, adopt_owner=False)
    assert _last_owner(path) == started["accountUuid"]


def test_spawn_on_the_home_login_adopts_the_resumed_session(tmp_path: Path) -> None:
    from agent_team_backend.ws_handlers import _claude_home_adopt

    started, now = _account(_id()), _account(_id())
    vault = _account_vault(tmp_path, _account(_id()))
    (tmp_path / "home" / ".claude.json").write_text(json.dumps({"oauthAccount": now}), encoding="utf-8")
    path = _transcript(tmp_path / "home" / ".claude" / "projects", [_owner_row(started)])
    assert _claude_home_adopt(vault, f"claude --resume {SID}") == SID
    assert _last_owner(path) == now["accountUuid"]
