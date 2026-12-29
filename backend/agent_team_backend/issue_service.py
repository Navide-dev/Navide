"""Cloud issue operations for the Agent-Team backend.

Lists and manages repository issues on the host detected from the `origin`
remote: GitHub via the `gh` CLI, GitLab via the `glab` CLI. Both CLIs infer the
repo from the working directory, so gh runs in ``cwd=workspace_path`` exactly
like :mod:`git_service`; glab runs outside it, see :func:`_run_glab`.

The `gh` and `glab` JSON shapes differ; this module normalizes both into one
provider-agnostic schema so the frontend never branches on provider:

    Issue       { number, title, state, author, labels[], assignees[], updated_at, url }
    IssueDetail = Issue + { body, created_at, comments[] }
    IssueComment{ author, body, created_at }

All I/O is via asyncio subprocesses so the FastAPI event loop is never blocked.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import tempfile
from contextvars import ContextVar
from pathlib import Path
from time import monotonic
from typing import Any

from agent_team_backend.host_shell import run_allowlisted_text, started_by_batch

log = logging.getLogger("agent_team_backend.issue_service")

# Issue calls hit the network — allow more headroom than git_service's 15s.
_TIMEOUT = 30.0

_NUM_RE = re.compile(r"^\d+$")

# Only the authenticated Host's fixed public entry installs this policy.
# Context-local state prevents concurrent requests borrowing another caller's
# permissions; legacy Host operations retain their existing behavior.
_public_shell_policy: ContextVar[tuple[str, frozenset[str]] | None] = ContextVar(
    "issue_public_shell_policy", default=None
)
_public_deadline: ContextVar[float | None] = ContextVar("issue_public_deadline", default=None)


# ─── input validation ─────────────────────────────────────────────────────────

def _validate_number(value: Any) -> str | None:
    """Return None if *value* is a valid issue number, else an error string."""
    if not _NUM_RE.match(str(value).strip()):
        return "invalid issue number (expected digits)"
    return None


def _validate_state(value: str) -> str | None:
    if value not in ("open", "closed"):
        return "invalid state (expected 'open' or 'closed')"
    return None


# ─── subprocess helper ────────────────────────────────────────────────────────

async def _run(
    args: list[str], cwd: str, text: str | None = None, env: dict[str, str] | None = None
) -> tuple[int, str, str]:
    """Run a CLI command; return (returncode, stdout, stderr).

    A missing executable maps to rc 127 so callers can distinguish
    "CLI not installed" from a normal non-zero exit.
    """
    policy = _public_shell_policy.get()
    if policy is not None:
        mode, commands = policy
        executable = args[0] if args else ""
        allowed = mode == "full" or (mode == "allowlist" and executable in commands) or (
            mode == "denylist" and executable not in commands
        )
        if not allowed:
            raise PermissionError("Issue provider command denied by Execution Policy")
    deadline = _public_deadline.get()
    remaining = deadline - monotonic() if deadline is not None else _TIMEOUT
    if remaining <= 0:
        return 128, "", "Issue request timed out"
    given: dict[str, Any] = {} if text is None else {"input_text": text}
    if env is not None:
        given["env"] = env
    return await run_allowlisted_text(args, cwd, timeout=min(_TIMEOUT, remaining), **given)


async def public_request(
    operation: str, workspace_path: str, arguments: dict[str, Any], policy: dict[str, Any]
) -> dict[str, Any]:
    """Execute one fixed Issue operation with Host-derived executable policy."""
    fields = {
        "provider": (), "list": ("limit",), "get": ("number",),
        "create": ("title", "body"), "comment": ("number", "body"),
        "set_state": ("number", "state"),
    }
    if operation not in fields or set(arguments) - set(fields[operation]):
        raise ValueError("Invalid public Issue operation")
    required = {
        "provider": (), "list": (), "get": ("number",),
        "create": ("title",), "comment": ("number", "body"),
        "set_state": ("number", "state"),
    }
    if any(key not in arguments for key in required[operation]):
        raise ValueError("Missing public Issue argument")
    for key, value in arguments.items():
        if key in ("number", "limit"):
            if type(value) is not int or (key == "number" and value < 0):
                raise ValueError("Invalid public Issue numeric argument")
        elif not isinstance(value, str):
            raise ValueError("Invalid public Issue text argument")
    if operation == "set_state" and arguments["state"] not in ("open", "closed"):
        raise ValueError("Invalid public Issue state")
    if set(policy) != {"mode", "shell"}:
        raise ValueError("Invalid Host Issue execution policy")
    mode, commands = policy.get("mode"), policy.get("shell")
    if mode not in ("full", "allowlist", "denylist") or not isinstance(commands, list) or not all(
        isinstance(command, str) for command in commands
    ):
        raise ValueError("Invalid Host Issue execution policy")
    token = _public_shell_policy.set((mode, frozenset(commands)))
    deadline_token = _public_deadline.set(monotonic() + _TIMEOUT)
    try:
        if operation == "provider":
            return await detect_provider(workspace_path)
        if operation == "list":
            return await list_issues(workspace_path, arguments.get("limit", 30))
        if operation == "get":
            return await get_issue(workspace_path, arguments.get("number"))
        if operation == "create":
            return await create_issue(workspace_path, arguments.get("title", ""), arguments.get("body", ""))
        if operation == "comment":
            return await comment_issue(workspace_path, arguments.get("number"), arguments.get("body", ""))
        return await set_issue_state(workspace_path, arguments.get("number"), arguments.get("state", ""))
    finally:
        _public_deadline.reset(deadline_token)
        _public_shell_policy.reset(token)


# ─── provider detection ───────────────────────────────────────────────────────

def _detect_host(remote_url: str) -> str:
    """Map an origin remote URL to 'github' | 'gitlab' | 'unknown'.

    Handles https, ssh:// and scp-style (git@host:owner/repo) forms. A host
    containing 'gitlab' covers gitlab.com and self-hosted GitLab; GitHub is
    matched on github.com only (custom enterprise domains aren't detectable).
    """
    m = re.search(r"(?:https?://|ssh://)?(?:[^@/]*@)?([^/:]+)", remote_url.strip())
    host = (m.group(1).lower() if m else "")
    if "github.com" in host:
        return "github"
    if "gitlab" in host:
        return "gitlab"
    return "unknown"


async def _host_of(workspace_path: str) -> tuple[str, str]:
    """Return (host, origin_url) for the workspace's origin remote."""
    rc, out, _ = await _run(
        ["git", "config", "--get", "remote.origin.url"], workspace_path
    )
    url = out.strip() if rc == 0 else ""
    return _detect_host(url), url


def _cli_for(host: str) -> str:
    return "gh" if host == "github" else "glab"


_REMOTE_SETTINGS = ["git", "config", "-z", "--get-regexp", r"^(url|remote)\."]
#: Fixed: what it is about may hold a credential, in a key as well as a value.
#: By language, English for one that is not here.
_GIT_TOO_OLD = {
    "en-US": "Update git to version 2.31 or later to use GitLab issues in this project.",
    "zh-TW": "請把 git 更新到 2.31 以上的版本，才能在這個專案使用 GitLab 議題。",
    "zh-CN": "请把 git 更新到 2.31 或更高版本，才能在这个项目中使用 GitLab issue。",
    "ja-JP": "このプロジェクトで GitLab の Issue を使うには、git を 2.31 以降に更新してください。",
    "ko-KR": "이 프로젝트에서 GitLab 이슈를 사용하려면 git을 2.31 이상으로 업데이트해 주세요.",
    "de-DE": "Aktualisieren Sie git auf Version 2.31 oder neuer, um GitLab-Issues in diesem Projekt zu verwenden.",
    "es-ES": "Actualiza git a la versión 2.31 o posterior para usar las incidencias de GitLab en este proyecto.",
    "fr-FR": "Mettez git à jour vers la version 2.31 ou ultérieure pour utiliser les tickets GitLab dans ce projet.",
    "pt-BR": "Atualize o git para a versão 2.31 ou posterior para usar as issues do GitLab neste projeto.",
    "ru-RU": "Обновите git до версии 2.31 или новее, чтобы работать с issue GitLab в этом проекте.",
    "vi-VN": "Hãy cập nhật git lên phiên bản 2.31 trở lên để dùng issue GitLab trong dự án này.",
}


def _config_entries(listing: str) -> list[tuple[str, str]]:
    """The (key, value) pairs of `git config -z`; a key without a value is true."""
    pairs = (entry.partition("\n") for entry in listing.split("\0") if entry)
    return [(key, value if separator else "true") for key, separator, value in pairs]


async def _run_glab(args: list[str], workspace_path: str, text: str | None = None) -> tuple[int, str, str]:
    """Run glab for this repo without its repo-local glab config.

    glab picks the instance and the project from the remotes, so an empty
    directory is not enough: `glab auth status` would check every signed-in
    instance instead. It runs with a git directory of its own that borrows the
    repo's config through `commondir`, as a linked worktree does; glab looks for
    its local config in the former.

    Settings that hold only for the repo's own git directory (`includeIf
    "gitdir:"`, `config.worktree`) would be lost there, and with them the project
    a remote stands for. So the remotes and URL rewrites in effect in the repo go
    along in the environment. They may hold credentials: never log them. A git
    from before 2.31 does not read them there, so glab runs only once git shows
    them in the new directory too.
    """
    env = dict(os.environ)
    rc, common_dir, _ = await _run(["git", "rev-parse", "--git-common-dir"], workspace_path)
    with tempfile.TemporaryDirectory(prefix="navide-glab-", ignore_cleanup_errors=True) as tmp:
        git_dir = Path(tmp) / "git"
        git_dir.mkdir()
        (git_dir / "HEAD").write_bytes(b"ref: refs/heads/main\n")
        env["GIT_DIR"] = str(git_dir)
        if rc == 0:
            common = Path(workspace_path, common_dir.strip()).resolve()
            (git_dir / "commondir").write_bytes(f"{common.as_posix()}\n".encode())
            found, settings, err = await _run(_REMOTE_SETTINGS, workspace_path)
            if found not in (0, 1):  # 1 is none; anything else, and glab could take another project
                return found, "", err
            before = env.get("GIT_CONFIG_COUNT", "")
            number = int(before) if before.isdecimal() else 0
            entries = _config_entries(settings)
            for number, (key, value) in enumerate(entries, number):
                env[f"GIT_CONFIG_KEY_{number}"], env[f"GIT_CONFIG_VALUE_{number}"] = key, value
            if entries:
                env["GIT_CONFIG_COUNT"] = str(number + 1)
                found, settings, err = await _run(_REMOTE_SETTINGS, tmp, env=env)
                if found not in (0, 1):
                    return found, "", err
                if _config_entries(settings)[-len(entries):] != entries:
                    from agent_team_backend import mobile_settings

                    return 1, "", _GIT_TOO_OLD.get(mobile_settings.desktop_language(), _GIT_TOO_OLD["en-US"])
        given = () if text is None else (text,)
        return await _run(args, tmp, *given, env=env)


async def _run_cli(args: list[str], workspace_path: str, text: str | None = None) -> tuple[int, str, str]:
    """Run gh in the repo, or glab for it (see `_run_glab`)."""
    if args[0] == "glab":
        return await _run_glab(args, workspace_path, text)
    given = () if text is None else (text,)
    return await _run(args, workspace_path, *given)


async def detect_provider(workspace_path: str) -> dict[str, Any]:
    """Report which issue host this repo uses and whether its CLI is ready.

    Returns: {ok, provider, host, cli_available, authenticated, error}
    where provider ∈ {'github','gitlab','unknown'}.
    """
    if not workspace_path:
        return {"ok": False, "provider": "unknown", "host": "", "cli_available": False, "authenticated": False, "error": "no workspace"}
    host, url = await _host_of(workspace_path)
    if host == "unknown":
        return {"ok": True, "provider": "unknown", "host": "", "cli_available": False, "authenticated": False, "error": ""}
    cli = _cli_for(host)
    rc, _out, err = await _run_cli([cli, "auth", "status"], workspace_path)
    cli_available = rc != 127
    authenticated = rc == 0
    return {
        "ok": True,
        "provider": host,
        "host": url,
        "cli_available": cli_available,
        "authenticated": authenticated,
        "error": "" if authenticated else (err.strip() or f"{cli} not available"),
    }


# ─── normalization ────────────────────────────────────────────────────────────

def _norm_state(value: str) -> str:
    s = (value or "").lower()
    if s in ("open", "opened", "reopened"):
        return "open"
    if s in ("closed", "close"):
        return "closed"
    return s


def _norm_gh_issue(d: dict, detail: bool = False) -> dict[str, Any]:
    author = d.get("author") or {}
    issue = {
        "number": d.get("number"),
        "title": d.get("title") or "",
        "state": _norm_state(d.get("state") or ""),
        "author": author.get("login") or author.get("name") or "",
        "labels": [(l.get("name") or "") for l in (d.get("labels") or [])],
        "assignees": [(a.get("login") or "") for a in (d.get("assignees") or [])],
        "updated_at": d.get("updatedAt") or "",
        "url": d.get("url") or "",
    }
    if detail:
        issue["body"] = d.get("body") or ""
        issue["created_at"] = d.get("createdAt") or ""
        issue["comments"] = [
            {
                "author": ((c.get("author") or {}).get("login") or ""),
                "body": c.get("body") or "",
                "created_at": c.get("createdAt") or "",
            }
            for c in (d.get("comments") or [])
        ]
    return issue


def _norm_glab_issue(d: dict, detail: bool = False) -> dict[str, Any]:
    author = d.get("author") or {}
    issue = {
        # iid is the per-project number used by every glab subcommand (id is global).
        "number": d.get("iid"),
        "title": d.get("title") or "",
        "state": _norm_state(d.get("state") or ""),
        "author": author.get("username") or author.get("name") or "",
        "labels": list(d.get("labels") or []),  # already a flat list of strings
        "assignees": [(a.get("username") or "") for a in (d.get("assignees") or [])],
        "updated_at": d.get("updated_at") or "",
        "url": d.get("web_url") or "",
    }
    if detail:
        issue["body"] = d.get("description") or ""
        issue["created_at"] = d.get("created_at") or ""
        # Comments live under "Notes" (capitalized); drop system activity entries
        # (e.g. "set status to New") which carry system=true.
        notes = d.get("Notes") or d.get("notes") or []
        issue["comments"] = [
            {
                "author": ((n.get("author") or {}).get("username") or ""),
                "body": n.get("body") or "",
                "created_at": n.get("created_at") or "",
            }
            for n in notes
            if not n.get("system")
        ]
    return issue


# ─── public API ───────────────────────────────────────────────────────────────

async def list_issues(workspace_path: str, limit: int = 30) -> dict[str, Any]:
    host, _ = await _host_of(workspace_path)
    if host == "unknown":
        return {"ok": False, "provider": "unknown", "issues": [], "error": "no supported issue host for this repo"}
    n = max(1, min(int(limit or 30), 100))
    if host == "github":
        rc, out, err = await _run(
            ["gh", "issue", "list", "--state", "all", "--limit", str(n),
             "--json", "number,title,state,labels,assignees,updatedAt,author,url"],
            workspace_path,
        )
        norm = _norm_gh_issue
    else:
        rc, out, err = await _run_glab(
            ["glab", "issue", "list", "--all", "--output", "json", "--per-page", str(n)],
            workspace_path,
        )
        norm = _norm_glab_issue
    if rc != 0:
        return {"ok": False, "provider": host, "issues": [], "error": err.strip() or "issue list failed"}
    try:
        raw = json.loads(out or "[]") or []
    except json.JSONDecodeError:
        return {"ok": False, "provider": host, "issues": [], "error": "could not parse issue list output"}
    return {"ok": True, "provider": host, "issues": [norm(d) for d in raw], "error": ""}


async def get_issue(workspace_path: str, number: Any) -> dict[str, Any]:
    err = _validate_number(number)
    if err:
        return {"ok": False, "error": err}
    host, _ = await _host_of(workspace_path)
    if host == "unknown":
        return {"ok": False, "error": "no supported issue host for this repo"}
    num = str(number).strip()
    if host == "github":
        rc, out, e = await _run(
            ["gh", "issue", "view", num,
             "--json", "number,title,body,state,labels,assignees,author,createdAt,url,comments"],
            workspace_path,
        )
        norm = _norm_gh_issue
    else:
        rc, out, e = await _run_glab(
            ["glab", "issue", "view", num, "--output", "json", "--comments"],
            workspace_path,
        )
        norm = _norm_glab_issue
    if rc != 0:
        return {"ok": False, "error": e.strip() or "issue view failed"}
    try:
        raw = json.loads(out or "{}") or {}
    except json.JSONDecodeError:
        return {"ok": False, "error": "could not parse issue view output"}
    return {"ok": True, "provider": host, "issue": norm(raw, detail=True), "error": ""}


#: glab has no option that reads a text, but it can send a request as it is, to
#: the host and the project it would take itself.
_API_POST = ["--method", "POST", "-H", "Content-Type: application/json", "--input", "-"]
_GH_REPO = re.compile(r"https://([\w.-]+)/([\w.-]+/[\w.-]+)", re.ASCII)
#: What GH_REPO may be, [HOST/]OWNER/REPO or a link, with nothing cmd.exe reads.
_GH_REPO_NAMED = re.compile(r"[\w.@:~][\w.@:~-]*/[\w.@:~/-]+", re.ASCII)
#: A link, for its host and OWNER/REPO: gh does not look at the rest either.
_GH_REPO_LINK = re.compile(
    r"(?:https?|ssh|git)://(?:[^/?#\s]*@)?([\w.][\w.-]*)(?::\d+)?/([\w.-]+/[\w.-]+?)(?:\.git)?/?(?:[?#]\S*)?", re.ASCII)
#: By language, English for one that is not here.
_GH_REPO_ODD = {
    "en-US": "The environment variable GH_REPO is not written correctly, so no issue was created. Change it to the OWNER/REPO format and try again.",
    "zh-TW": "環境變數 GH_REPO 的寫法不對，所以沒有開議題。請改成 OWNER/REPO 的格式，再試一次。",
    "zh-CN": "环境变量 GH_REPO 的写法不对，所以没有创建 issue。请改成 OWNER/REPO 的格式，再试一次。",
    "ja-JP": "環境変数 GH_REPO の書き方が正しくないため、Issue を作成しませんでした。OWNER/REPO の形式に直してから、もう一度お試しください。",
    "ko-KR": "환경 변수 GH_REPO의 형식이 올바르지 않아 이슈를 만들지 않았어요. OWNER/REPO 형식으로 바꾼 뒤 다시 시도해 주세요.",
    "de-DE": "Die Umgebungsvariable GH_REPO ist nicht richtig angegeben, daher wurde kein Issue erstellt. Ändern Sie sie in das Format OWNER/REPO und versuchen Sie es erneut.",
    "es-ES": "La variable de entorno GH_REPO no está bien escrita, así que no se creó ninguna incidencia. Cámbiala al formato OWNER/REPO e inténtalo de nuevo.",
    "fr-FR": "La variable d’environnement GH_REPO n’est pas écrite correctement, aucun ticket n’a donc été créé. Mettez-la au format OWNER/REPO et réessayez.",
    "pt-BR": "A variável de ambiente GH_REPO não está escrita corretamente, então nenhuma issue foi criada. Mude-a para o formato OWNER/REPO e tente novamente.",
    "ru-RU": "Переменная окружения GH_REPO задана неправильно, поэтому issue не создана. Приведите её к формату OWNER/REPO и повторите попытку.",
    "vi-VN": "Biến môi trường GH_REPO viết chưa đúng nên chưa tạo issue nào. Hãy sửa thành định dạng OWNER/REPO rồi thử lại.",
}


async def create_issue(workspace_path: str, title: str, body: str = "") -> dict[str, Any]:
    if not (title or "").strip():
        return {"ok": False, "error": "title is required"}
    host, _ = await _host_of(workspace_path)
    if host == "unknown":
        return {"ok": False, "error": "no supported issue host for this repo"}
    text: list[str] = []  # for its standard input
    by_batch = await asyncio.to_thread(started_by_batch, _cli_for(host))
    if host == "github" and by_batch:
        # `gh issue create` takes a title only as an argument. `gh api` takes
        # both as JSON, but not the host: name the repo the former would use.
        # That is the one in GH_REPO, which `gh repo view` has to be told.
        named = os.environ.get("GH_REPO") or ""
        if link := _GH_REPO_LINK.fullmatch(named):
            named = f"{link[1]}/{link[2]}"
        if named and not _GH_REPO_NAMED.fullmatch(named):
            from agent_team_backend import mobile_settings

            return {"ok": False, "error": _GH_REPO_ODD.get(mobile_settings.desktop_language(), _GH_REPO_ODD["en-US"])}
        view = ["gh", "repo", "view", *([named] if named else []), "--json", "url", "--jq", ".url"]
        rc, out, err = await _run(view, workspace_path)
        repo = _GH_REPO.fullmatch(out.strip()) if rc == 0 else None
        if repo is None:
            return {"ok": False, "error": err.strip() or "issue create failed"}
        args = ["gh", "api", "--hostname", repo[1], f"repos/{repo[2]}/issues", *_API_POST, "--jq", ".html_url"]
        text = [json.dumps({"title": title, "body": body or ""})]
    elif host == "github":
        args = ["gh", "issue", "create", "--title", title, "--body", body or ""]
    elif by_batch:
        args = ["glab", "api", "projects/:fullpath/issues", *_API_POST]
        text = [json.dumps({"title": title, "description": body or ""})]
    else:
        args = ["glab", "issue", "create", "--title", title, "--description", body or "", "--yes"]
    rc, out, err = await _run_cli(args, workspace_path, *text)
    if rc != 0:
        return {"ok": False, "error": err.strip() or "issue create failed"}
    # Both CLIs print the new issue URL on stdout; surface it best-effort.
    url = ""
    if args[:2] == ["glab", "api"]:
        with contextlib.suppress(ValueError, AttributeError):
            out = json.loads(out).get("web_url")
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("http"):
            url = line
    return {"ok": True, "url": url, "error": ""}


async def comment_issue(workspace_path: str, number: Any, body: str) -> dict[str, Any]:
    err = _validate_number(number)
    if err:
        return {"ok": False, "error": err}
    if not (body or "").strip():
        return {"ok": False, "error": "comment body is required"}
    host, _ = await _host_of(workspace_path)
    if host == "unknown":
        return {"ok": False, "error": "no supported issue host for this repo"}
    num = str(number).strip()
    text: list[str] = []  # for its standard input
    by_batch = await asyncio.to_thread(started_by_batch, _cli_for(host))
    if host == "github":
        args = ["gh", "issue", "comment", num, "--body", body]
        if by_batch:
            args[-2:], text = ["--body-file", "-"], [body]
    elif by_batch:
        args = ["glab", "api", f"projects/:fullpath/issues/{num}/notes", *_API_POST]
        text = [json.dumps({"body": body})]
    else:
        args = ["glab", "issue", "note", num, "--message", body]
    rc, _out, e = await _run_cli(args, workspace_path, *text)
    if rc != 0:
        return {"ok": False, "error": e.strip() or "comment failed"}
    return {"ok": True, "error": ""}


async def set_issue_state(workspace_path: str, number: Any, state: str) -> dict[str, Any]:
    err = _validate_number(number) or _validate_state(state)
    if err:
        return {"ok": False, "error": err}
    host, _ = await _host_of(workspace_path)
    if host == "unknown":
        return {"ok": False, "error": "no supported issue host for this repo"}
    num = str(number).strip()
    sub = "close" if state == "closed" else "reopen"
    cli = _cli_for(host)
    rc, _out, e = await _run_cli([cli, "issue", sub, num], workspace_path)
    if rc != 0:
        return {"ok": False, "error": e.strip() or f"issue {sub} failed"}
    return {"ok": True, "error": ""}
