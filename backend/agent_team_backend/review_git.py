"""The Git settings an AI review works with.

The CLI runs read-only git commands for the reviewer without asking. This gives
them the user's own settings, through the environment, in place of what the
project's settings would start. Which settings those are is git_read_settings'
to say; nothing here is a second list of them.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any, Mapping

from . import git_read_settings
from .git_read_settings import Runner, SettingsUnreadable

#: Where neither the user has a value nor "" is one that Git takes: the program
#: or the way Git uses when nothing is set, and for a text conversion one that
#: changes nothing. A merge shown again without the project's program is a conflict.
_DEFAULTS = {
    ("diff", "textconv"): "cat",
    ("gpg", "program"): "gpg",
    ("merge", "driver"): "false",
    ("submodule", "update"): "checkout",
}
_GPG_DEFAULTS = {"ssh": "ssh-keygen", "x509": "gpgsm"}
#: Git runs what these name even when it is "", so there is no way to do without.
_NEEDS_A_PROGRAM = {("diff", "external"), ("diff", "command")}

#: The first version that takes settings from the environment.
_SINCE = (2, 31)


#: How Git says that it will do nothing in a folder, for the reviewer as for us.
_NO_REPOSITORY = re.compile("not a git repository|dubious ownership|must be run in a work tree")


class WithoutGit(Exception):
    """The reviewer gets no git command. *reason* is a key of NOT_USED, *env*
    what to add to the environment all the same."""

    def __init__(self, reason: str, env: Mapping[str, str]) -> None:
        super().__init__(reason)
        self.reason, self.env = reason, dict(env)


async def environment(cwd: str, run: Runner) -> dict[str, str]:
    """What to add to the reviewer's environment for the project at *cwd*.
    Raises WithoutGit."""
    answers = {"core.fsmonitor": "false", "core.hookspath": os.devnull}
    rc, out, *_ = await run(["git", "version"], cwd)
    if rc == 127:
        return {}  # no Git here, so none for the reviewer either
    version = re.search(r"(\d+)\.(\d+)", out) if rc == 0 else None
    if version is None:
        raise WithoutGit("unreadable", _as_environment(answers))
    if (int(version[1]), int(version[2])) < _SINCE:
        raise WithoutGit("old", _as_environment(answers))
    try:
        answers = {
            "core.fsmonitor": await _users(cwd, run, "core.fsmonitor") or "false",
            "core.hookspath": await _users(cwd, run, "core.hooksPath") or os.devnull,
        }
        seen: set[str] = set()
        folders = [cwd]
        needed = False
        while folders:
            found = await asyncio.gather(*(git_read_settings.project_programs(folder, run) for folder in folders))
            for folder, programs in zip(folders, found, strict=True):
                for key, value in programs.items():
                    section, _, rest = key.partition(".")
                    if section == "remote":
                        continue  # of these the first counts, and no connection is made
                    name, _, variable = rest.rpartition(".")
                    if section == "filter":
                        # A diff or a status writes down which files it found
                        # unchanged. With another filter than the project's that
                        # may be one `git add` would then wrongly pass over.
                        answers["diff.autorefreshindex"] = "false"
                    if value is not None:
                        answers[key] = value
                    elif (section, variable) in _NEEDS_A_PROGRAM:
                        needed = True  # the others are answered all the same
                    elif section == "hook":
                        answers[f"hook.{name}.enabled"] = "false"
                    else:
                        default = _GPG_DEFAULTS.get(name) if section == "gpg" else None
                        answers.setdefault(key, default or _DEFAULTS.get((section, variable), ""))
            seen.update(folders)
            inside = await asyncio.gather(*(_inside(folder, cwd, run, _as_environment(answers)) for folder in folders))
            folders = [folder for folder in dict.fromkeys(sum(inside, [])) if folder not in seen]
    except SettingsUnreadable as error:
        raise WithoutGit("unreadable", _as_environment(answers)) from error
    if needed:
        raise WithoutGit("programs", _as_environment(answers))
    return _as_environment(answers)


async def _users(cwd: str, run: Runner, key: str) -> str:
    """The user's own value of *key*, "" without one."""
    value = ""
    for scope in ("--system", "--global"):
        rc, out, *_ = await run(["git", "config", scope, "--includes", "--get", key], cwd)
        value = out.rstrip("\n") if rc == 0 else value
    return value


async def _inside(folder: str, cwd: str, run: Runner, env: Mapping[str, str]) -> list[str]:
    """The checked out repositories *folder*'s own one lists, and its other
    working trees in *cwd*: the reviewer can go to one, and it has settings of
    its own."""
    full = {**os.environ, **env, "LC_ALL": "C"}
    rc, out, *rest = await run(["git", "rev-parse", "--show-toplevel"], folder, env=full)
    if rc != 0:
        if rest and _NO_REPOSITORY.search(rest[0]):
            return []
        raise SettingsUnreadable("git rev-parse failed")
    top = out.rstrip("\n")
    rc, out, *_ = await run(["git", "ls-files", "--stage", "-z", "--full-name", "--", ":/"], folder, env=full)
    if rc != 0 or "�" in out:
        raise SettingsUnreadable("git ls-files failed")
    links = [os.path.join(top, item.partition("\t")[2]) for item in out.split("\0") if item.startswith("160000 ")]
    end = "\0"
    rc, out, *_ = await run(["git", "worktree", "list", "--porcelain", "-z"], folder, env=full)
    if rc == 129:  # before 2.36
        end = "\n"
        rc, out, *_ = await run(["git", "rev-parse", "--git-common-dir"], folder, env=full)
        if rc != 0 or await asyncio.to_thread(_has_a_tree_on_two_lines, Path(folder, out.rstrip("\n"))):
            raise SettingsUnreadable("git worktree list would not be clear")
        rc, out, *_ = await run(["git", "worktree", "list", "--porcelain"], folder, env=full)
    lines = out.split(end)
    if rc != 0 or "\ufffd" in out:
        raise SettingsUnreadable("git worktree list failed")
    trees = [line.removeprefix("worktree ") for line in lines if line.startswith("worktree ")]

    def there() -> list[str]:
        project = Path(cwd).resolve()
        # An inner repository names its git directory as a working tree, too.
        out = [[place for place in places if place != top and os.path.lexists(os.path.join(place, ".git"))]
               for places in (links, trees)]
        return out[0] + [tree for tree in out[1] if project in Path(tree).resolve().parents]

    return await asyncio.to_thread(there)


def _has_a_tree_on_two_lines(git_dir: Path) -> bool:
    try:
        return any(b"\n" in file.read_bytes().rstrip(b"\n") for file in git_dir.glob("worktrees/*/gitdir"))
    except OSError:
        return True


def _as_environment(answers: Mapping[str, str]) -> dict[str, str]:
    env = git_read_settings.reading_env({})
    if "diff.autorefreshindex" in answers:
        env["GIT_OPTIONAL_LOCKS"] = "0"
    # After the ones the user's environment holds, if any: the last one counts.
    before = os.environ.get("GIT_CONFIG_COUNT", "")
    first = int(before) if before.isdecimal() else 0
    for number, (key, value) in enumerate(answers.items(), first):
        env[f"GIT_CONFIG_KEY_{number}"], env[f"GIT_CONFIG_VALUE_{number}"] = key, value
    env["GIT_CONFIG_COUNT"] = str(first + len(answers))
    # The git the reviewer's shell finds may be another one than ours. In this
    # form, one that is too old for the above stops at once.
    env["GIT_CONFIG_PARAMETERS"] = " ".join(
        filter(None, (os.environ.get("GIT_CONFIG_PARAMETERS"), "'navide.review'='true'")))
    return env


# ── a review without Git ─────────────────────────────────────────────────────

GIT_RULES = ("Bash(git:*)", "PowerShell(git:*)")

#: The user's sentence for each reason.
NOT_USED = {
    "programs": {
        "en-US": "This project's Git settings run programs, so this review did not use Git commands.",
        "zh-TW": "這個專案的 Git 設定會執行程式，這次審查沒有使用 Git 指令。",
        "zh-CN": "这个项目的 Git 设置会执行程序，这次审查没有使用 Git 命令。",
        "ja-JP": "このプロジェクトの Git 設定はプログラムを実行するため、このレビューでは Git コマンドを使いませんでした。",
        "ko-KR": "이 프로젝트의 Git 설정이 프로그램을 실행하므로 이번 검토에서는 Git 명령을 사용하지 않았어요.",
        "de-DE": "Die Git-Einstellungen dieses Projekts führen Programme aus, daher wurden bei diesem Review keine Git-Befehle verwendet.",
        "es-ES": "La configuración de Git de este proyecto ejecuta programas, así que esta revisión no usó comandos de Git.",
        "fr-FR": "Les réglages Git de ce projet exécutent des programmes, donc cette revue n’a pas utilisé de commandes Git.",
        "pt-BR": "As configurações do Git deste projeto executam programas, então esta revisão não usou comandos do Git.",
        "ru-RU": "Настройки Git этого проекта запускают программы, поэтому при этой проверке команды Git не использовались.",
        "vi-VN": "Cài đặt Git của dự án này có chạy chương trình nên lần duyệt này không dùng lệnh Git.",
    },
    "unreadable": {
        "en-US": "This project's Git settings could not be checked, so this review did not use Git commands.",
        "zh-TW": "無法確認這個專案的 Git 設定，這次審查沒有使用 Git 指令。",
        "zh-CN": "无法确认这个项目的 Git 设置，这次审查没有使用 Git 命令。",
        "ja-JP": "このプロジェクトの Git 設定を確認できなかったため、このレビューでは Git コマンドを使いませんでした。",
        "ko-KR": "이 프로젝트의 Git 설정을 확인할 수 없어 이번 검토에서는 Git 명령을 사용하지 않았어요.",
        "de-DE": "Die Git-Einstellungen dieses Projekts konnten nicht geprüft werden, daher wurden bei diesem Review keine Git-Befehle verwendet.",
        "es-ES": "No se pudo comprobar la configuración de Git de este proyecto, así que esta revisión no usó comandos de Git.",
        "fr-FR": "Les réglages Git de ce projet n’ont pas pu être vérifiés, donc cette revue n’a pas utilisé de commandes Git.",
        "pt-BR": "Não foi possível verificar as configurações do Git deste projeto, então esta revisão não usou comandos do Git.",
        "ru-RU": "Не удалось проверить настройки Git этого проекта, поэтому при этой проверке команды Git не использовались.",
        "vi-VN": "Không kiểm tra được cài đặt Git của dự án này nên lần duyệt này không dùng lệnh Git.",
    },
    "old": {
        "en-US": "Git on this computer is too old, so this review did not use Git commands."
                 " Update Git to 2.31 or later to have them back.",
        "zh-TW": "電腦上的 Git 版本太舊，這次審查沒有使用 Git 指令。更新 Git 到 2.31 以上就能恢復。",
        "zh-CN": "电脑上的 Git 版本太旧，这次审查没有使用 Git 命令。更新 Git 到 2.31 以上就能恢复。",
        "ja-JP": "このコンピューターの Git のバージョンが古すぎるため、このレビューでは Git コマンドを使いませんでした。Git を 2.31 以降に更新すると、また使えるようになります。",
        "ko-KR": "이 컴퓨터의 Git 버전이 너무 오래되어 이번 검토에서는 Git 명령을 사용하지 않았어요. Git을 2.31 이상으로 업데이트하면 다시 사용할 수 있어요.",
        "de-DE": "Git auf diesem Computer ist zu alt, daher wurden bei diesem Review keine Git-Befehle verwendet. Aktualisieren Sie Git auf 2.31 oder neuer, damit sie wieder verwendet werden.",
        "es-ES": "La versión de Git de este ordenador es demasiado antigua, así que esta revisión no usó comandos de Git. Actualiza Git a la versión 2.31 o posterior para poder volver a usarlos.",
        "fr-FR": "La version de Git sur cet ordinateur est trop ancienne, donc cette revue n’a pas utilisé de commandes Git. Mettez à jour Git vers la version 2.31 ou ultérieure pour les retrouver.",
        "pt-BR": "A versão do Git neste computador é antiga demais, então esta revisão não usou comandos do Git. Atualize o Git para a versão 2.31 ou posterior para que eles voltem a ser usados.",
        "ru-RU": "Версия Git на этом компьютере слишком старая, поэтому при этой проверке команды Git не использовались. Обновите Git до версии 2.31 или новее, чтобы они снова использовались.",
        "vi-VN": "Phiên bản Git trên máy tính này quá cũ nên lần duyệt này không dùng lệnh Git. Cập nhật Git lên 2.31 trở lên để dùng lại được.",
    },
}

_GIT = re.compile(r"\s*(?:\w+=\S*\s+|timeout\s+\S+\s+|(?:command|env|nice|time|xargs)\s+)*git(?:\s|$)")
#: What a git command is written together with.
_BESIDE_GIT = re.compile(r"\s*(?:cat|cd|echo|grep|head|sort|tail|true|wc)(?:\s|$)")


def only_git(denial: Any) -> bool:
    """Whether what was refused is a git command and nothing else."""
    asked = denial.get("tool_input") if isinstance(denial, dict) else None
    command = asked.get("command") if isinstance(asked, dict) else None
    parts = [part for part in re.split(r"[;&|\n]+", command) if part.strip()] if isinstance(command, str) else []
    return any(map(_GIT.match, parts)) and all(_GIT.match(part) or _BESIDE_GIT.match(part) for part in parts)
