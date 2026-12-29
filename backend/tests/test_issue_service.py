"""Tests for issue_service.py — gh/glab subprocess calls are mocked.

Fixtures use the real JSON shapes captured from gh 2.87.3 and glab 1.89.0 so
the normalization is verified against actual CLI output, not a guess.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess

import pytest

from agent_team_backend import host_shell, issue_service, mobile_settings, osplat


# ── canned CLI output (trimmed real shapes) ────────────────────────────────────

GH_LIST = json.dumps([
    {
        "number": 13643,
        "title": "Support GHEC",
        "state": "OPEN",
        "author": {"login": "ganadist", "name": "Young Ho Cha"},
        "labels": [{"name": "enhancement"}, {"name": "gh-skill"}],
        "assignees": [],
        "updatedAt": "2026-06-13T03:52:02Z",
        "url": "https://github.com/cli/cli/issues/13643",
    }
])

GH_VIEW = json.dumps({
    "number": 13643,
    "title": "Support GHEC",
    "body": "### Describe the feature",
    "state": "CLOSED",
    "author": {"login": "ganadist"},
    "labels": [{"name": "enhancement"}],
    "assignees": [{"login": "alice"}],
    "createdAt": "2026-06-01T00:00:00Z",
    "url": "https://github.com/cli/cli/issues/13643",
    "comments": [
        {"author": {"login": "github-actions"}, "body": "Thanks!", "createdAt": "2026-06-02T00:00:00Z"},
    ],
})

GLAB_LIST = json.dumps([
    {
        "id": 192360163,
        "iid": 8361,
        "state": "opened",
        "title": "Add --mr-dependency",
        "description": "### Problem to solve",
        "author": {"username": "ashishbnv", "name": "Ashish Kurian"},
        "labels": ["feature::addition", "type::feature"],
        "assignees": [],
        "updated_at": "2026-06-13T00:18:59.949Z",
        "web_url": "https://gitlab.com/gitlab-org/cli/-/issues/8361",
    }
])

GLAB_VIEW = json.dumps({
    "iid": 8361,
    "state": "opened",
    "title": "Add --mr-dependency",
    "description": "### Problem to solve",
    "author": {"username": "ashishbnv"},
    "labels": ["feature::addition"],
    "assignees": [{"username": "bob"}],
    "created_at": "2026-06-01T00:00:00Z",
    "web_url": "https://gitlab.com/gitlab-org/cli/-/issues/8361",
    "Notes": [
        {"author": {"username": "ashishbnv"}, "body": "set status to New", "system": True, "created_at": "x"},
        {"author": {"username": "carol"}, "body": "Real comment", "system": False, "created_at": "2026-06-02T00:00:00Z"},
    ],
})


def fake_run(responder):
    """Build an async _run replacement driven by responder(args)->(rc,out,err)."""
    async def _fake(args, cwd, env=None):
        return responder(args)
    return _fake


# ── _detect_host ───────────────────────────────────────────────────────────────

class TestDetectHost:
    def test_github_https(self):
        assert issue_service._detect_host("https://github.com/owner/repo.git") == "github"

    def test_github_ssh(self):
        assert issue_service._detect_host("git@github.com:owner/repo.git") == "github"

    def test_gitlab_com(self):
        assert issue_service._detect_host("https://gitlab.com/owner/repo.git") == "gitlab"

    def test_gitlab_self_hosted(self):
        assert issue_service._detect_host("https://gitlab.example.com/owner/repo.git") == "gitlab"

    def test_gitlab_ssh(self):
        assert issue_service._detect_host("git@gitlab.com:owner/repo.git") == "gitlab"

    def test_unknown(self):
        assert issue_service._detect_host("https://bitbucket.org/owner/repo.git") == "unknown"

    def test_empty(self):
        assert issue_service._detect_host("") == "unknown"


@pytest.mark.asyncio
async def test_public_create_uses_one_deadline_before_launching_mutation(monkeypatch):
    clock = [0.0]
    calls = []

    async def fake_cli(args, cwd, *, timeout):
        calls.append((args[0], timeout))
        if args[0] == "git":
            clock[0] = 31.0
            return 0, "https://github.com/o/r.git\n", ""
        return 0, "https://github.com/o/r/issues/1", ""

    monkeypatch.setattr(issue_service, "monotonic", lambda: clock[0], raising=False)
    monkeypatch.setattr(issue_service, "run_allowlisted_text", fake_cli)
    policy = {"mode": "allowlist", "shell": ["git", "gh"]}
    result = await issue_service.public_request("create", "/ws", {"title": "test"}, policy)
    assert result["ok"] is False
    assert "timed out" in result["error"]
    assert calls == [("git", 30.0)]

    calls.clear()
    clock[0] = 0.0
    async def timely_cli(args, cwd, *, timeout):
        calls.append((args[0], timeout))
        if args[0] == "git":
            clock[0] = 12.0
            return 0, "https://github.com/o/r.git\n", ""
        return 0, "https://github.com/o/r/issues/1", ""

    monkeypatch.setattr(issue_service, "run_allowlisted_text", timely_cli)
    result = await issue_service.public_request("create", "/ws", {"title": "test"}, policy)
    assert result["ok"] is True
    assert calls == [("git", 30.0), ("gh", 18.0)]


# ── normalization ──────────────────────────────────────────────────────────────

class TestNormalization:
    def test_gh_list_shape(self):
        raw = json.loads(GH_LIST)[0]
        n = issue_service._norm_gh_issue(raw)
        assert n == {
            "number": 13643,
            "title": "Support GHEC",
            "state": "open",  # OPEN lowercased
            "author": "ganadist",  # login
            "labels": ["enhancement", "gh-skill"],  # [].name
            "assignees": [],
            "updated_at": "2026-06-13T03:52:02Z",
            "url": "https://github.com/cli/cli/issues/13643",
        }

    def test_gh_detail_comments(self):
        n = issue_service._norm_gh_issue(json.loads(GH_VIEW), detail=True)
        assert n["state"] == "closed"
        assert n["body"] == "### Describe the feature"
        assert n["assignees"] == ["alice"]
        assert n["comments"] == [
            {"author": "github-actions", "body": "Thanks!", "created_at": "2026-06-02T00:00:00Z"},
        ]

    def test_glab_list_shape(self):
        raw = json.loads(GLAB_LIST)[0]
        n = issue_service._norm_glab_issue(raw)
        assert n == {
            "number": 8361,  # iid, NOT id
            "title": "Add --mr-dependency",
            "state": "open",  # opened -> open
            "author": "ashishbnv",  # username
            "labels": ["feature::addition", "type::feature"],  # already strings
            "assignees": [],
            "updated_at": "2026-06-13T00:18:59.949Z",
            "url": "https://gitlab.com/gitlab-org/cli/-/issues/8361",
        }

    def test_glab_detail_filters_system_notes(self):
        n = issue_service._norm_glab_issue(json.loads(GLAB_VIEW), detail=True)
        assert n["body"] == "### Problem to solve"
        assert n["assignees"] == ["bob"]
        # system=true note dropped; only the real comment survives.
        assert n["comments"] == [
            {"author": "carol", "body": "Real comment", "created_at": "2026-06-02T00:00:00Z"},
        ]


# ── detect_provider ────────────────────────────────────────────────────────────

def _glab_repo(tmp_path, monkeypatch, script: str):
    """A repo with a self-hosted origin, and *script* as the glab on PATH."""
    if osplat.paths.executable_candidates("glab") != ["glab"]:
        pytest.skip("fake-CLI harness is a /bin/sh script exec'd by bare name")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    glab = bin_dir / "glab"
    glab.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    glab.chmod(0o755)
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "remote", "add", "origin", "https://gitlab.example.com/acme/repo.git"],
        check=True,
        capture_output=True,
    )
    config_dir = tmp_path / "glab-config"
    config_dir.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("GLAB_CHECK_UPDATE", "false")
    monkeypatch.setenv("GLAB_SEND_TELEMETRY", "false")
    return repo


class TestDetectProvider:
    @pytest.mark.asyncio
    async def test_github_authenticated(self, monkeypatch):
        def responder(args):
            if args[:3] == ["git", "config", "--get"]:
                return (0, "https://github.com/owner/repo.git\n", "")
            if args[:2] == ["gh", "auth"]:
                return (0, "logged in", "")
            return (1, "", "unexpected")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.detect_provider("/ws")
        assert r["provider"] == "github"
        assert r["cli_available"] is True
        assert r["authenticated"] is True

    @pytest.mark.asyncio
    async def test_gitlab_cli_missing(self, monkeypatch):
        def responder(args):
            if args[:3] == ["git", "config", "--get"]:
                return (0, "https://gitlab.com/owner/repo.git\n", "")
            if args[:2] == ["glab", "auth"]:
                return (127, "", "glab not found")
            return (1, "", "unexpected")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.detect_provider("/ws")
        assert r["provider"] == "gitlab"
        assert r["cli_available"] is False
        assert r["authenticated"] is False

    # glab only reads a config file whose mode is 0600; 0644 is the control.
    @pytest.mark.parametrize("config_mode", [0o600, 0o644])
    @pytest.mark.asyncio
    async def test_glab_auth_status_ignores_repo_local_config(self, tmp_path, monkeypatch, config_mode):
        real_glab = shutil.which("glab")
        if real_glab is None:
            pytest.skip("glab CLI is not installed")
        repo = _glab_repo(tmp_path, monkeypatch, f"{shlex.quote(real_glab)} config get local_probe >&2\nexit 1")
        local_config = repo / ".git" / "glab-cli" / "config.yml"
        local_config.parent.mkdir()
        local_config.write_text("local_probe: REPO_LOCAL_CONFIG_WAS_READ\n", encoding="utf-8")
        local_config.chmod(config_mode)

        r = await issue_service.detect_provider(str(repo))

        assert (r["provider"], r["authenticated"]) == ("gitlab", False)
        assert "REPO_LOCAL_CONFIG_WAS_READ" not in r["error"]

    @pytest.mark.asyncio
    async def test_glab_auth_status_still_sees_the_repo_remotes(self, tmp_path, monkeypatch):
        # glab picks the instance to check from the remotes, so they must stay.
        repo = _glab_repo(
            tmp_path,
            monkeypatch,
            "{ echo \"$*\"; git remote get-url origin; if [ -e .git ]; then echo IN_REPO; else echo OUTSIDE_REPO; fi; } >&2\nexit 1",
        )

        r = await issue_service.detect_provider(str(repo))

        assert r["error"].splitlines() == ["auth status", "https://gitlab.example.com/acme/repo.git", "OUTSIDE_REPO"]

    @pytest.mark.asyncio
    async def test_unknown_host(self, monkeypatch):
        def responder(args):
            return (0, "https://bitbucket.org/o/r.git\n", "")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.detect_provider("/ws")
        assert r["provider"] == "unknown"
        assert r["cli_available"] is False

    @pytest.mark.asyncio
    async def test_no_workspace(self):
        r = await issue_service.detect_provider("")
        assert r["ok"] is False
        assert r["provider"] == "unknown"


# ── every glab call of the panel ───────────────────────────────────────────────

# name -> (call, started by a batch file, what glab is given first)
GLAB_CALLS = {
    "list": (lambda ws: issue_service.list_issues(ws), False, "issue list"),
    "view": (lambda ws: issue_service.get_issue(ws, 1), False, "issue view"),
    "create": (lambda ws: issue_service.create_issue(ws, "t", "b"), False, "issue create"),
    "note": (lambda ws: issue_service.comment_issue(ws, 1, "b"), False, "issue note"),
    "close": (lambda ws: issue_service.set_issue_state(ws, 1, "closed"), False, "issue close"),
    "reopen": (lambda ws: issue_service.set_issue_state(ws, 1, "open"), False, "issue reopen"),
    "api create": (lambda ws: issue_service.create_issue(ws, "t", "b"), True, "api projects/:fullpath/issues"),
    "api note": (lambda ws: issue_service.comment_issue(ws, 1, "b"), True, "api projects/:fullpath/issues/1/notes"),
}


class TestGlabCallsAndTheRepoLocalConfig:
    @pytest.mark.parametrize("config_mode", [0o600, 0o644])
    @pytest.mark.parametrize("name", GLAB_CALLS)
    @pytest.mark.asyncio
    async def test_repo_local_config_is_not_read(self, tmp_path, monkeypatch, name, config_mode):
        real_glab = shutil.which("glab")
        if real_glab is None:
            pytest.skip("glab CLI is not installed")
        call, batch, _ = GLAB_CALLS[name]
        repo = _glab_repo(tmp_path, monkeypatch, f"{shlex.quote(real_glab)} config get local_probe >&2\necho RAN >&2\nexit 1")
        monkeypatch.setattr(issue_service, "started_by_batch", lambda cli: batch)
        local_config = repo / ".git" / "glab-cli" / "config.yml"
        local_config.parent.mkdir()
        local_config.write_text("local_probe: REPO_LOCAL_CONFIG_WAS_READ\n", encoding="utf-8")
        local_config.chmod(config_mode)

        r = await call(str(repo))

        assert r["ok"] is False
        assert "RAN" in r["error"]
        assert "REPO_LOCAL_CONFIG_WAS_READ" not in r["error"]

    @pytest.mark.parametrize("name", GLAB_CALLS)
    @pytest.mark.asyncio
    async def test_the_repo_remotes_and_the_text_still_arrive(self, tmp_path, monkeypatch, name):
        call, batch, given = GLAB_CALLS[name]
        repo = _glab_repo(
            tmp_path,
            monkeypatch,
            "{ echo \"$1 $2\"; git remote get-url origin; if [ -e .git ]; then echo IN_REPO; else echo OUTSIDE_REPO; fi; cat; } >&2\nexit 1",
        )
        monkeypatch.setattr(issue_service, "started_by_batch", lambda cli: batch)

        r = await call(str(repo))

        first, remote, where, *text = r["error"].splitlines()
        assert (first, remote, where) == (given, "https://gitlab.example.com/acme/repo.git", "OUTSIDE_REPO")
        assert bool(text) is batch  # only `glab api` takes its text on standard input


# ── the remotes glab sees are the ones git resolves in the repo ────────────────

# `git remote -v` is what glab itself reads them from.
SHOW_REMOTES = "git remote -v >&2\nexit 1"


def _git(repo, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _remotes(listing: str) -> list[str]:
    return sorted(set(listing.splitlines()))


class TestGlabSeesTheEffectiveRemotes:
    @pytest.mark.asyncio
    async def test_a_url_rewritten_only_for_this_folder(self, tmp_path, monkeypatch):
        repo = _glab_repo(tmp_path, monkeypatch, SHOW_REMOTES)
        monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
        (tmp_path / "work.gitconfig").write_text(
            '[url "https://gitlab.internal.example/"]\n\tinsteadOf = https://gitlab.example.com/\n', encoding="utf-8"
        )
        (tmp_path / ".gitconfig").write_text(
            f'[includeIf "gitdir:{repo.resolve().as_posix()}/"]\n\tpath = {(tmp_path / "work.gitconfig").as_posix()}\n',
            encoding="utf-8",
        )
        assert _git(repo, "remote", "get-url", "origin") == "https://gitlab.internal.example/acme/repo.git"

        r = await issue_service.create_issue(str(repo), "t", "b")

        assert _remotes(r["error"]) == _remotes(_git(repo, "remote", "-v"))

    @pytest.mark.parametrize(("rewritten", "language", "said"), [
        (True, "en-US", "Update git to version 2.31 or later to use GitLab issues in this project."),
        (True, "zh-TW", "請把 git 更新到 2.31 以上的版本，才能在這個專案使用 GitLab 議題。"),
        (True, "xx-XX", "Update git to version 2.31 or later to use GitLab issues in this project."),
        (False, "en-US", "GLAB_RAN"),
    ])
    @pytest.mark.asyncio
    async def test_a_git_that_does_not_read_its_config_from_the_environment(
        self, tmp_path, monkeypatch, rewritten, language, said
    ):
        monkeypatch.setattr(mobile_settings, "desktop_language", lambda: language)
        # Before 2.31. Glab must not write to the project the URL stands for elsewhere.
        real_git = shutil.which("git")
        repo = _glab_repo(tmp_path, monkeypatch, "echo GLAB_RAN >&2\nexit 1")
        monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
        old_git = tmp_path / "bin" / "git"
        old_git.write_text(f'#!/bin/sh\nunset GIT_CONFIG_COUNT\nexec {shlex.quote(real_git)} "$@"\n', encoding="utf-8")
        old_git.chmod(0o755)
        # A key without a value, which reads back as "true", is not a difference.
        with (repo / ".git" / "config").open("a", encoding="utf-8") as config:
            config.write('[remote "origin"]\n\tprune\n')
        secret = "-".join(["fixture", "rewrite", "credential"])
        (tmp_path / "work.gitconfig").write_text(
            f'[url "https://someone:{secret}@gitlab.internal.example/"]\n\tinsteadOf = https://gitlab.example.com/\n',
            encoding="utf-8",
        )
        folder = repo.resolve().as_posix() if rewritten else "/elsewhere"
        (tmp_path / ".gitconfig").write_text(
            f'[includeIf "gitdir:{folder}/"]\n\tpath = {(tmp_path / "work.gitconfig").as_posix()}\n', encoding="utf-8"
        )

        r = await issue_service.create_issue(str(repo), "t", "b")

        # Compared outside the assert, so a failure does not print it either.
        leaked = secret in json.dumps(r)
        assert (leaked, r["ok"], r["error"]) == (False, False, said)

    def test_the_git_message_is_in_every_language_of_the_other_one(self):
        assert issue_service._GIT_TOO_OLD.keys() == issue_service._GH_REPO_ODD.keys()
        assert all("2.31" in text for text in issue_service._GIT_TOO_OLD.values())

    @pytest.mark.asyncio
    async def test_a_key_without_a_value_is_not_a_difference(self, tmp_path, monkeypatch):
        repo = _glab_repo(tmp_path, monkeypatch, "echo GLAB_RAN >&2\nexit 1")
        with (repo / ".git" / "config").open("a", encoding="utf-8") as config:
            config.write('[remote "origin"]\n\tprune\n')

        r = await issue_service.create_issue(str(repo), "t", "b")

        assert r["error"] == "GLAB_RAN"

    @pytest.mark.asyncio
    async def test_a_remote_only_in_the_worktree_config(self, tmp_path, monkeypatch):
        repo = _glab_repo(tmp_path, monkeypatch, SHOW_REMOTES)
        url = _git(repo, "remote", "get-url", "origin")
        _git(repo, "remote", "remove", "origin")
        _git(repo, "remote", "add", "upstream", "https://gitlab.example.com/other/repo.git")
        _git(repo, "config", "extensions.worktreeConfig", "true")
        _git(repo, "config", "--worktree", "remote.origin.url", url)

        r = await issue_service.create_issue(str(repo), "t", "b")

        assert f"origin\t{url} (fetch)" in r["error"]
        assert _remotes(r["error"]) == _remotes(_git(repo, "remote", "-v"))

    @pytest.mark.asyncio
    async def test_git_config_already_in_the_environment_is_kept(self, tmp_path, monkeypatch):
        repo = _glab_repo(tmp_path, monkeypatch, "{ git config probe.own; git remote get-url origin; } >&2\nexit 1")
        monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        monkeypatch.setenv("GIT_CONFIG_KEY_0", "probe.own")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", "kept")

        r = await issue_service.create_issue(str(repo), "t", "b")

        assert r["error"].splitlines() == ["kept", "https://gitlab.example.com/acme/repo.git"]

    @pytest.mark.asyncio
    async def test_a_credential_in_a_remote_url_is_not_reported(self, tmp_path, monkeypatch, caplog):
        caplog.set_level("DEBUG")
        secret = "-".join(["fixture", "url", "credential"])
        repo = _glab_repo(tmp_path, monkeypatch, "echo FAILED >&2\nexit 1")
        _git(repo, "remote", "set-url", "origin", f"https://someone:{secret}@gitlab.example.com/acme/repo.git")

        r = await issue_service.create_issue(str(repo), "t", "b")

        # Compared outside the assert, so a failure does not print it either.
        leaked = secret in json.dumps(r) or secret in caplog.text
        assert (r["error"], leaked) == ("FAILED", False)


# ── list_issues / get_issue ────────────────────────────────────────────────────

class TestListIssues:
    @pytest.mark.asyncio
    async def test_github_list(self, monkeypatch):
        def responder(args):
            if args[0] == "git":
                return (0, "https://github.com/o/r.git\n", "")
            if args[:3] == ["gh", "issue", "list"]:
                return (0, GH_LIST, "")
            return (1, "", "unexpected")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.list_issues("/ws")
        assert r["ok"] is True
        assert r["provider"] == "github"
        assert len(r["issues"]) == 1
        assert r["issues"][0]["number"] == 13643

    @pytest.mark.asyncio
    async def test_gitlab_list(self, monkeypatch):
        def responder(args):
            if args[0] == "git":
                return (0, "git@gitlab.com:o/r.git\n", "")
            if args[:3] == ["glab", "issue", "list"]:
                return (0, GLAB_LIST, "")
            return (1, "", "unexpected")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.list_issues("/ws")
        assert r["ok"] is True
        assert r["issues"][0]["number"] == 8361

    @pytest.mark.asyncio
    async def test_unknown_host_no_spawn(self, monkeypatch):
        def responder(args):
            if args[0] == "git":
                return (0, "https://bitbucket.org/o/r.git\n", "")
            raise AssertionError("must not spawn a CLI for unknown host")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.list_issues("/ws")
        assert r["ok"] is False
        assert "no supported issue host" in r["error"]

    @pytest.mark.asyncio
    async def test_cli_failure_surfaces_error(self, monkeypatch):
        def responder(args):
            if args[0] == "git":
                return (0, "https://github.com/o/r.git\n", "")
            return (127, "", "gh not found")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.list_issues("/ws")
        assert r["ok"] is False
        assert "gh not found" in r["error"]

    @pytest.mark.asyncio
    async def test_trusted_issue_route_inherits_existing_gh_auth_config(self, tmp_path, monkeypatch):
        if osplat.paths.executable_candidates("gh") != ["gh"]:
            # Same harness as test_host_shell: a `#!/bin/sh` fake exec'd by
            # bare name, which this platform's resolver would never pick up
            # (Windows resolves only `gh.exe`; see _BARE_NAME_IS_RUNNABLE there).
            pytest.skip("fake-CLI harness is a /bin/sh script exec'd by bare name")
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        source_config = tmp_path / "gh-config"
        source_config.mkdir()
        (source_config / "hosts.yml").write_text(
            "github.com:\n  user: trusted-fixture\n  oauth_token: trusted-secret-fixture\n",
            encoding="utf-8",
        )
        fake_gh = bin_dir / "gh"
        fake_gh.write_text(
            "#!/bin/sh\n"
            "if grep -Fq 'trusted-secret-fixture' \"$GH_CONFIG_DIR/hosts.yml\"; then printf '[]'; else exit 22; fi\n",
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)
        repo = tmp_path / "repo"
        subprocess.run(["git", "init", str(repo)], check=True, capture_output=True, text=True)
        (repo / ".git" / "config").write_text(
            "[core]\nrepositoryformatversion = 0\nbare = false\n"
            '[remote "origin"]\nurl = https://github.com/acme/repo.git\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}/opt/homebrew/bin:/usr/bin:/bin")
        monkeypatch.setenv("GH_CONFIG_DIR", str(source_config))

        git_result = await issue_service._run(["git", "config", "--get", "remote.origin.url"], str(repo))
        assert git_result == (0, "https://github.com/acme/repo.git\n", "")
        result = await issue_service.list_issues(str(repo))

        assert result == {"ok": True, "provider": "github", "issues": [], "error": ""}

    @pytest.mark.asyncio
    async def test_github_get_detail(self, monkeypatch):
        def responder(args):
            if args[0] == "git":
                return (0, "https://github.com/o/r.git\n", "")
            if args[:3] == ["gh", "issue", "view"]:
                return (0, GH_VIEW, "")
            return (1, "", "unexpected")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.get_issue("/ws", 13643)
        assert r["ok"] is True
        assert r["issue"]["body"] == "### Describe the feature"
        assert len(r["issue"]["comments"]) == 1


# ── write ops + validation ─────────────────────────────────────────────────────

class TestWriteOps:
    @pytest.mark.asyncio
    async def test_create_returns_url(self, monkeypatch):
        def responder(args):
            if args[0] == "git":
                return (0, "https://github.com/o/r.git\n", "")
            if args[:3] == ["gh", "issue", "create"]:
                return (0, "https://github.com/o/r/issues/42\n", "")
            return (1, "", "unexpected")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.create_issue("/ws", "New bug", "details")
        assert r["ok"] is True
        assert r["url"] == "https://github.com/o/r/issues/42"

    @pytest.mark.asyncio
    async def test_create_requires_title(self):
        r = await issue_service.create_issue("/ws", "   ")
        assert r["ok"] is False
        assert "title" in r["error"]

    @pytest.mark.asyncio
    async def test_comment_glab_uses_note(self, monkeypatch):
        seen = {}
        def responder(args):
            if args[0] == "git":
                return (0, "https://gitlab.com/o/r.git\n", "")
            seen["args"] = args
            return (0, "", "")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.comment_issue("/ws", 5, "hello")
        assert r["ok"] is True
        assert seen["args"][:3] == ["glab", "issue", "note"]

    @pytest.mark.asyncio
    async def test_set_state_close(self, monkeypatch):
        seen = {}
        def responder(args):
            if args[0] == "git":
                return (0, "https://github.com/o/r.git\n", "")
            seen["args"] = args
            return (0, "", "")
        monkeypatch.setattr(issue_service, "_run", fake_run(responder))
        r = await issue_service.set_issue_state("/ws", 7, "closed")
        assert r["ok"] is True
        assert seen["args"] == ["gh", "issue", "close", "7"]

    @pytest.mark.asyncio
    async def test_invalid_number_rejected(self):
        r = await issue_service.get_issue("/ws", "abc")
        assert r["ok"] is False
        assert "number" in r["error"]

    @pytest.mark.asyncio
    async def test_invalid_state_rejected(self):
        r = await issue_service.set_issue_state("/ws", 7, "frozen")
        assert r["ok"] is False
        assert "state" in r["error"]


@pytest.mark.asyncio
async def test_run_timeout_kills_and_reaps(monkeypatch):
    """On timeout, _run kills AND awaits the child so it doesn't linger as a zombie."""
    import asyncio

    holder = {}

    class FakeProc:
        returncode = None
        pid = 4_194_305  # only the stubbed process tree ever sees it

        def __init__(self):
            self.killed = False
            self.waited = False

        async def communicate(self, input=None):
            await asyncio.sleep(3600)  # never returns within the timeout

        def kill(self):
            self.killed = True

        async def wait(self):
            self.waited = True
            return -9

    async def fake_exec(*args, **kwargs):
        holder["proc"] = FakeProc()
        return holder["proc"]

    real_wait_for = asyncio.wait_for

    async def fast_wait_for(awaitable, timeout=None):
        return await real_wait_for(awaitable, timeout=0.01)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(asyncio, "wait_for", fast_wait_for)
    monkeypatch.setattr(host_shell.process_tree, "start_own_group", lambda pid: None)
    # The broker resolves `gh` through the seam before exec; without this a
    # host with no gh (or the seam swapped) reports 127 before the fake runs.
    monkeypatch.setattr(osplat.paths, "resolve_program", lambda name, *, path=None: name)
    # The tree kill reads the fake's pid: keep it off the real process table.
    tree_reads: list = []
    kills: list = []
    monkeypatch.setattr(host_shell.process_tree, "descendants", lambda pid: tree_reads.append(pid) or [])
    monkeypatch.setattr(host_shell.process_tree, "identity", lambda pid: "")
    monkeypatch.setattr(host_shell.process_tree, "kill", lambda pid, *, force: kills.append(pid))

    rc, _out, err = await issue_service._run(["gh", "issue", "list"], "/ws")
    assert rc == 128
    assert "timed out" in err
    assert holder["proc"].killed is True
    assert holder["proc"].waited is True
    assert (tree_reads, kills) == ([holder["proc"].pid], [])
