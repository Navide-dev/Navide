"""Every place that starts git, and which of them take the project's settings as they are.

A read that Navide makes by itself goes through git_read_settings. What does
not is listed here with the reason, so that a new one is a decision.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "agent_team_backend"
ROOT = BACKEND.parents[1]

#: Calls that hand a command over as it is.
AS_IT_IS = {
    "_run", "_run_bytes", "_run_capped", "_run_with_input", "_run_with_timeout",
    "run_allowlisted_text", "run_allowlisted_capped", "run_allowlisted_bytes", "run_public_allowlisted_text",
}


def _name(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


def _by_function(source: str, is_one) -> Counter[str]:
    """How often *is_one* holds in each top function or method."""
    found: Counter[str] = Counter()

    def walk(node: ast.AST, inside: str) -> None:
        if not inside and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inside = node.name
        if is_one(node):
            found[inside] += 1
        for child in ast.iter_child_nodes(node):
            walk(child, inside)

    walk(ast.parse(source), "")
    return found


def as_it_is(source: str) -> Counter[str]:
    return _by_function(source, lambda n: isinstance(n, ast.Call) and _name(n) in AS_IT_IS)


def plain_arena(source: str) -> Counter[str]:
    return _by_function(source, lambda n: isinstance(n, ast.Call) and _name(n) in ("_git", "_git_ok") and not any(
        k.arg == "read" and isinstance(k.value, ast.Constant) and k.value.value is True for k in n.keywords))


def names_git(source: str) -> bool:
    return any(
        isinstance(n, (ast.List, ast.Tuple)) and n.elts
        and isinstance(n.elts[0], ast.Constant) and n.elts[0].value == "git"
        for n in ast.walk(ast.parse(source)))


#: The runners themselves, and the reads that ask git_read_settings first.
CAREFUL = {
    "_run": 1, "_run_with_input": 1, "_run_capped": 1, "_run_with_timeout": 1, "_run_snapshot_git": 1,
    "_read": 1, "_read_capped": 1, "_run_offline": 1, "_look": 1, "_limited": 1, "_checkout_snapshot": 1,
    "stage_files": 1, "stage_all": 1, "commit": 2, "_why_not_apply": 1, "_goes_through": 1,
}
#: Starts none of the project's programs: it opens no file of the project.
OPENS_NOTHING = {
    "_read_status": 1, "conflict_stages": 1, "get_config": 2, "_configured_remote_url": 4, "show_file": 1,
    "list_remotes": 1, "_resolve_git_dir": 1, "_resolve_global_excludes": 1,
    "get_recent_commit_messages": 1,
}
#: The user starts it, as in a terminal: it changes something or connects.
THE_USER_STARTS_IT = {
    "cherry_pick": 1, "create_tag": 2, "delete_tag": 1, "resolve_conflict_ours": 2, "resolve_conflict_theirs": 2,
    "mark_resolved": 1, "discard_changes": 1, "add_worktree": 1, "remove_worktree": 1, "prune_worktrees": 1,
    "lock_worktree": 1, "unlock_worktree": 1, "move_worktree": 1, "repair_worktree": 1, "set_config": 1,
    "rebase_on": 1, "restore_file_from_branch": 1, "clean_untracked": 1, "push_set_upstream": 1, "fetch": 1,
    "pull_only": 1, "push_only": 1, "pull_rebase": 1, "push_force": 1, "apply_patch": 1, "merge_branch": 1,
    "merge_into": 3, "abort_operation": 1, "revert_commit": 1, "add_remote": 1, "connect_to_remote": 7,
    "remove_remote": 1, "checkout_remote_branch": 1, "create_branch": 1, "switch_branch": 1, "checkout_commit": 1,
    "reset_to_commit": 1, "delete_branch": 1, "stash_push": 1, "_stash_through_config": 1, "stash_pop": 1, "stash_apply": 1, "stash_drop": 1,
    "amend_commit": 2, "undo_last_commit": 1, "_run_unstage": 3, "sync": 2, "init_repo": 1, "clone_repo": 1,
    "add_to_gitignore": 2,
}
#: Not git: the checks that come with the project.
THE_PROJECTS_CHECKS = {"check_staged": 2}
#: Nothing calls them.
NOT_CALLED = {"get_staged_diff": 1, "get_working_diff": 3}

ARENA = {
    "_git_commit": 1, "_git_ok": 1,  # the runners
    "start_run": 6, "_commit_worktree": 1, "merge_preview": 1, "_build_mix": 4, "merge": 3, "cleanup": 4,
}
#: The other modules that write a git command, for something that opens no file or by git_read_settings.
OTHERS = {
    "arena.py", "credentials_scan.py", "evolve_service.py", "git_read_settings.py", "git_service.py", "host_shell.py",
    "issue_service.py", "pane_temp.py", "review_git.py", "ws_handlers.py",
}


def _source(name: str) -> str:
    return (BACKEND / name).read_text(encoding="utf-8")


def test_the_git_service() -> None:
    known: Counter[str] = Counter()
    for group in (CAREFUL, OPENS_NOTHING, THE_USER_STARTS_IT, THE_PROJECTS_CHECKS, NOT_CALLED):
        assert not known.keys() & group.keys()
        known.update(group)
    assert as_it_is(_source("git_service.py")) == +known, (
        "a git command that Navide starts by itself goes through _read, _run_offline or _look; "
        "one that the user starts is added to a list above")


def test_the_arena() -> None:
    assert plain_arena(_source("arena.py")) == Counter(ARENA)


def test_no_other_module_starts_git() -> None:
    assert {
        path.relative_to(BACKEND).as_posix() for path in BACKEND.rglob("*.py")
        if names_git(path.read_text(encoding="utf-8"))
    } == OTHERS


def test_the_app_itself_starts_no_git() -> None:
    starts = re.compile(r"""(?:spawn|exec|run|fork)\w*\(\s*['"`]git(?:\.exe)?['"`]\s*,\s*\[""")
    found = {
        path.relative_to(ROOT).as_posix()
        for folder in ("src", "packages") for kind in ("ts", "vue", "mjs", "cjs", "js")
        for path in (ROOT / folder).rglob(f"*.{kind}")
        if not {"node_modules", "dist", "__tests__"} & set(path.parts) and ".test." not in path.name
        and starts.search(path.read_text(encoding="utf-8", errors="replace"))
    }
    # A tool for someone writing a plugin, started by hand.
    assert found == {"packages/plugin-sdk/bin/dev-bridge.mjs"}


def test_a_new_one_is_seen() -> None:
    source = _source("git_service.py")
    new = source + '\n\nasync def peek(path):\n    return await _run(["git", "diff"], path)\n'
    assert as_it_is(new) - as_it_is(source) == Counter({"peek": 1})
    more = source.replace("await _look(", "await _run(", 1)
    assert as_it_is(more) != as_it_is(source)
    arena = _source("arena.py")
    assert plain_arena(arena.replace(", read=True", "", 1)) != plain_arena(arena)
    assert names_git('run(["git", "status"])') and not names_git('run(["gh"])')
