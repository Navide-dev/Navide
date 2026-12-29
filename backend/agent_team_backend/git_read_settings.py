"""Which Git settings Navide's own reads use.

Navide reads a project's status, changes and history by itself. Those reads take
the settings that matter here from the user's own configuration, or do without
them. What the user starts (a commit, a merge, a fetch) does not come through
here and works as in a terminal.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shlex
import tempfile
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Mapping, Sequence

from agent_team_backend.osplat import paths

#: Runs one git command: (args, cwd, env=...) -> (rc, stdout, ...).
Runner = Callable[..., Awaitable[Sequence[Any]]]


class SettingsUnreadable(Exception):
    """The settings could not be read, so the command must not run."""


#: Whether the reads under way are an AI review's: of the changes, or for the Git
#: its reviewer gets. They stay protected while the user has the protection for
#: looking at Git turned off. ``on`` is asked at every step of a read, some of
#: them only after another failed, so this goes along with the read, tasks and
#: threads it starts included, instead of being handed from one step to the next.
#: It says so of a read made for the review alone. Were the review ever to share
#: one read with another look at Git, as those share a status read under way, the
#: read would go by whoever asked first and this would no longer hold.
_for_a_review: ContextVar[bool] = ContextVar("git_reads_for_a_review", default=False)


@contextmanager
def for_a_review(protected: bool) -> Iterator[None]:
    """Reads in here are an AI review's. *protected*: whether the review leaves
    the project's settings out (review_project.applies)."""
    token = _for_a_review.set(protected)
    try:
        yield
    finally:
        _for_a_review.reset(token)


def on() -> bool:
    """Whether any of this applies: while Guard's master switch is on, and its
    own as well unless an AI review reads. As in guard.engine.switched_off, a
    switch that cannot be read counts as on."""
    from .guard import runtime

    try:
        return runtime.master_cached() is not False and (_for_a_review.get() or not runtime.switched_off("git"))
    except Exception:  # noqa: BLE001
        return True


#: A read never connects: a partial clone would otherwise fetch what it lacks.
#: The first is what recent versions of Git know; the second allows no protocol
#: in any version.
_NO_CONNECTION = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}

_PROJECT_SCOPES = frozenset({"local", "worktree"})
#: What git takes for a yes or a no, so for its own file monitor.
_BOOLEAN = re.compile(r"true|yes|on|false|no|off|[+-]?[0-9]+[kmg]?|", re.IGNORECASE)

#: What the two tools write into a project's settings, letter for letter:
#: {variable: (value, program, the rest of the command)}.
_KNOWN_FILTERS = {
    "lfs": {
        "clean": ("git-lfs clean -- %f", "git-lfs", " clean -- %f"),
        "smudge": ("git-lfs smudge -- %f", "git-lfs", " smudge -- %f"),
        "process": ("git-lfs filter-process", "git-lfs", " filter-process"),
    },
    "git-crypt": {
        "clean": ('"git-crypt" clean', "git-crypt", " clean"),
        "smudge": ('"git-crypt" smudge', "git-crypt", " smudge"),
    },
}
_KNOWN_TEXTCONV = {"git-crypt": ('"git-crypt" diff', "git-crypt", " diff")}


#: For a look of our own at a list Git keeps.
_QUIET = ("-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}")


def for_looking(args: Sequence[str]) -> list[str]:
    """*args*, a git command that only shows something, without what does not
    change the answer: the file monitor and a signature being checked."""
    if not on():
        return list(args)
    return [args[0], "-c", "core.fsmonitor=false", "-c", "log.showSignature=false", *args[1:]]


def reading_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for a read that looks at no file and starts no filter."""
    return {**(os.environ if env is None else env), **(_NO_CONNECTION if on() else {})}


@dataclass(frozen=True)
class _Entry:
    of_project: bool
    section: str
    name: str | None  # "" is a name too: [filter ""]
    variable: str
    value: str | None

    @property
    def key(self) -> str:
        return ".".join(part for part in (self.section, self.name, self.variable) if part is not None)


def _entry(scope: str, item: str) -> _Entry:
    key, newline, value = item.partition("\n")
    section, _, rest = key.partition(".")
    name, dot, variable = rest.rpartition(".")
    return _Entry(scope in _PROJECT_SCOPES, section, name if dot else None, variable, value if newline else None)


async def _read_entries(cwd: str, run: Runner) -> list[_Entry]:
    """Every setting in force for *cwd*, the later one winning."""
    rc, out, *rest = await run(["git", "config", "--list", "-z", "--show-scope"], cwd)
    if rc == 0:
        fields = out.split("\0")
        entries = [_entry(fields[i], fields[i + 1]) for i in range(0, len(fields) - 1, 2)]
    elif rc == 129:
        # Before 2.26 git cannot say where a setting comes from: ask per place.
        entries = []
        for scope in ("system", "global", "local", "worktree"):
            rc, out, *_ = await run(["git", "config", f"--{scope}", "--includes", "--list", "-z"], cwd)
            if rc == 0:
                entries += [_entry(scope, item) for item in out.split("\0")[:-1]]
            elif scope == "local":
                raise SettingsUnreadable("git config could not be read")
    else:
        raise SettingsUnreadable((rest[0].strip() if rest else "") or f"git config exited with {rc}")
    # A name that is not UTF-8 was not read as it is written, so it could not
    # be answered below either.
    if any("�" in entry.key for entry in entries if entry.of_project):
        raise SettingsUnreadable("git config holds a name that is not UTF-8")
    return entries


@dataclass(frozen=True)
class _Repository:
    git_dir: Path
    top: Path


def _text_of(path: Path) -> str | None:
    """The file as Git takes it, or None with a character in it that the two
    may take differently. Only "\\r\\n" is a line end besides "\\n"."""
    text = path.read_bytes().decode("utf-8", "surrogateescape").replace("\r\n", "\n")
    odd = any(c not in " \t\n" and (c < " " or c == "\x7f" or c.isspace()) for c in text)
    return None if odd else text


def _git_dir_of(folder: Path) -> Path | None:
    """The git directory *folder*/.git is or points to, read as Git reads it."""
    marker = folder / ".git"
    if marker.is_dir():
        return marker
    try:
        text = _text_of(marker) if marker.is_file() else None
    except OSError:
        return None
    path = (text or "").removeprefix("gitdir: ").rstrip("\n")
    if not text or not text.startswith("gitdir: ") or "\n" in path:
        return None
    target = (folder / path).resolve()
    return target if target.is_dir() else None


async def _repository_of(cwd: str, run: Runner, env: Mapping[str, str]) -> _Repository | None:
    """The repository Git finds for *cwd*. Asked of Git: which folder counts as
    one is more than its name. None without a working tree, or when unsure."""
    rc, out, *_ = await run(["git", "rev-parse", "--absolute-git-dir", "--show-toplevel"], cwd, env=env)
    lines = out.splitlines()
    if rc != 0 or len(lines) != 2 or "\ufffd" in out:
        return None
    return _Repository(Path(lines[0]), Path(lines[1]))


def _program(name: str, repository: _Repository | None, git_programs: str) -> str | None:
    """The installed program *name*, quoted for the shell Git runs it with.

    Looked for where that shell would: in Git's own folder (Git for Windows
    brings Git LFS along), then on PATH. Never one inside the project, as a
    folder of the project may be on PATH, and never by a relative PATH entry."""
    places = paths.git_program_dirs(git_programs)
    places += os.environ.get("PATH", "").split(os.pathsep)
    found = paths.resolve_program(name, path=os.pathsep.join(p for p in places if p and os.path.isabs(p)))
    if not found or repository is None:
        return None
    ours = [os.stat(repository.top), os.stat(repository.git_dir)]
    for place in (Path(found).resolve(), Path(os.path.abspath(found))):
        if any(os.path.samestat(os.stat(folder), our) for folder in place.parents for our in ours):
            return None
    return shlex.quote(Path(found).as_posix())


# ── which settings may start a program ───────────────────────────────────────
#: {section: variables} known to start no program when a status or a diff reads
#: them, with or without a name between the two.
_STARTS_NOTHING = {section: frozenset(variables.split()) for section, variables in {
    "core": "abbrev attributesfile autocrlf bare bigfilethreshold checkstat commentchar compression eol excludesfile"
            " filemode ignorecase logallrefupdates longpaths loosecompression precomposeunicode preloadindex protecthfs"
            " protectntfs quotepath repositoryformatversion safecrlf sharedrepository sparsecheckout sparsecheckoutcone"
            " splitindex symlinks trustctime untrackedcache whitespace worktree bigfilethreshold checkroundtripencoding"
            " commitgraph deltabasecachelimit disambiguate filesreflocktimeout fscache fsync fsyncmethod"
            " fsyncobjectfiles hidedotfiles maxtreedepth multipackindex notesref packedgitlimit packedgitwindowsize"
            " packedrefstimeout usereplacerefs warnambiguousrefs",
    "extensions": "compatobjectformat noop objectformat partialclone preciousobjects refstorage relativeworktrees"
                  " worktreeconfig",
    "remote": "fetch followremotehead mirror partialclonefilter promisor prune prunetags push pushurl skipdefaultupdate"
              " skipfetchall tagopt url",
    "branch": "autosetupmerge autosetuprebase description gh-merge-base github-pr-owner-number merge pushremote rebase"
              " remote sort vscode-merge-base",
    "user": "email name signingkey useconfigonly",
    "author": "email name",
    "committer": "email name",
    "submodule": "active branch fetchjobs fetchrecursesubmodules ignore propagatebranches recurse url",
    "diff": "algorithm autorefreshindex binary colormoved colormovedws context dirstat dstprefix guitool ignoresubmodules"
            " indentheuristic interhunkcontext mnemonicprefix noprefix orderfile relative renamelimit renames srcprefix"
            " statgraphwidth submodule suppressblankempty tool wordregex wserrorhighlight xfuncname",
    "status": "aheadbehind branch displaycommentprefix relativepaths renamelimit renames short showstash"
              " showuntrackedfiles submodulesummary",
    "log": "abbrevcommit date decorate diffmerges excludedecoration follow graphcolors initialdecorationset mailmap"
           " showroot showsignature",
    "format": "pretty notes",
    "blame": "blankboundary coloring date ignorerevsfile markignoredlines markunblamablelines showemail showroot",
    "grep": "column extendedregexp fallbacktonoindex fullname linenumber patterntype threads",
    "pack": "allowpackreuse deltacachelimit deltacachesize depth indexversion packsizelimit threads usebitmaps"
            " usesparse window windowmemory",
    "column": "branch clean status tag ui",
    "notes": "displayref mergestrategy rewritemode rewriteref",
    "versionsort": "prereleasesuffix suffix",
    "commit": "cleanup gpgsign status template verbose",
    "tag": "forcesignannotated gpgsign sort",
    "fetch": "all fsckobjects negotiationalgorithm output parallel prune prunetags recursesubmodules writecommitgraph",
    "pull": "ff octopus rebase twohead",
    "push": "autosetupremote default followtags gpgsign recursesubmodules useforceifincludes",
    "merge": "autostash branchdesc conflictstyle directoryrenames ff guitool log renamelimit renames renormalize stat"
             " suppressdest tool verbosity",
    "stash": "showincludeuntracked showpatch showstat",
    "apply": "ignorewhitespace whitespace",
    "checkout": "defaultremote guess thresholdforparallelism workers",
    "worktree": "guessremote userelativepaths",
    "clean": "requireforce",
    # What git gui and git flow note down for themselves.
    "gui": "blamehistoryctx commitmsgwidth copyblamethreshold diffcontext displayuntracked encoding fastcopyblame"
           " geometry matchtrackingbranch maxfilesdisplayed newbranchtemplate pruneduringfetch spellingdictionary"
           " tabsize trustmtime wmstate",
    "gitflow": "bugfix develop feature hotfix master release support versiontag",
    "rebase": "abbreviatecommands autosquash autostash forkpoint stat updaterefs",
    "rerere": "autoupdate enabled",
    "gc": "auto autodetach autopacklimit pruneexpire reflogexpire reflogexpireunreachable worktreepruneexpire",
    "maintenance": "auto strategy",
    "index": "recordendofindexentries recordoffsettable skiphash sparse threads version",
    "feature": "experimental manyfiles",
    "http": "extraheader postbuffer sslverify version",
    "init": "defaultbranch",
    "i18n": "commitencoding logoutputencoding",
    "lfs": "access locksverify repositoryformatversion",
}.items()}
#: Here the variable is a name somebody chose, or one of very many colours or hints.
_NONE_STARTS_ANYTHING = frozenset({"advice", "color", "pretty"})
#: Here a yes, a no or a number may still be the name of a program.
_NAMES_PROGRAMS = frozenset({
    "alias", "core", "credential", "diff", "difftool", "filter", "gpg", "hook", "merge", "mergetool", "sequence"})


def starts_nothing(section: str, variable: str) -> bool:
    """Whether this kind of setting is known to start no program during a read.
    One that is not known counts as one that does."""
    section = section.lower()
    return section in _NONE_STARTS_ANYTHING or variable.lower() in _STARTS_NOTHING.get(section, ())


async def project_programs(cwd: str, run: Runner) -> dict[str, str | None]:
    """The settings of the project at *cwd* that may start a program during a
    read, each with what to use in its place: the user's own value, the
    installed program for the two known tools, or None where there is neither.
    For a caller that cannot go through for_reading; it does not look at the
    repositories inside, for which it can be called in turn. Raises
    SettingsUnreadable."""
    entries = await _read_entries(cwd, run)
    users = {e.key: e.value for e in entries if not e.of_project}
    found = {
        e.key: e for e in {e.key: e for e in entries if e.of_project}.values()
        if not starts_nothing(e.section, e.variable)
        # What an included file holds is listed by itself.
        and e.section not in ("include", "includeif")
        and (e.section in _NAMES_PROGRAMS or not _BOOLEAN.fullmatch(e.value or ""))
    }
    answers = {key: users.get(key) for key in found}
    for key, entry in found.items():
        known = None
        if entry.section == "filter":
            known = _KNOWN_FILTERS.get(entry.name or "", {}).get(entry.variable)
        elif entry.section == "diff" and entry.variable == "textconv":
            known = _KNOWN_TEXTCONV.get(entry.name or "")
        if answers[key] is None and known and entry.value == known[0]:
            program = await _program_outside(known[1], cwd, run)
            answers[key] = program + known[2] if program else None
    for key, entry in found.items():
        if entry.section == "filter" and entry.variable == "required" and answers[key] is None:
            # Git gives up on a needed filter that is empty.
            kinds = [answers.get(f"filter.{entry.name}.{kind}", "") for kind in ("clean", "smudge", "process")]
            answers[key] = "false" if None in kinds else entry.value
    return answers


async def _program_outside(name: str, cwd: str, run: Runner) -> str | None:
    """The installed program *name*, unless it is in the repository at *cwd* or in one around it."""
    rc, out, *_ = await run(["git", "--exec-path"], cwd)
    found, folder = None, cwd
    while rc == 0 and folder:
        found = await asyncio.to_thread(_program, name, await _repository_of(folder, run, reading_env()), out.strip())
        if found is None:
            return None
        up, around, *_ = await run(["git", "rev-parse", "--show-superproject-working-tree"], folder, env=reading_env())
        folder = around.strip() if up == 0 else ""
    return found


# ── repositories inside the repository ───────────────────────────────────────
# Git asks each one for its own status, with that one's own settings, which
# nothing given to the outer command can answer by name. One that has a setting
# that may start a program is not looked into.

#: How long looking through them may take, in seconds, and how many at a time.
#: One not reached by then is not looked into, this time: what was found out is
#: kept below, so the next read goes on from there.
LOOK_THROUGH_SECONDS = 4.0
_LOOKED_AT_ONCE = 16

#: What a settings file holds when nothing in it needs Git to be told apart.
_SECTION_LINE = re.compile(r"\[([A-Za-z0-9-]+)(?:[ \t]+\"([^\"\\]*)\")?\][ \t]*")
_SETTING_LINE = re.compile(r"[ \t]*([A-Za-z][A-Za-z0-9-]*)[ \t]*=[ \t]*([^\"\\#;]*?)[ \t]*")
_GITLINK = re.compile(r"(?:\A|\0)160000 [0-9a-f]+ \d\t([^\0]*)")
_gitlinks: OrderedDict[str, tuple[tuple[int, int, int], tuple[str, ...]]] = OrderedDict()
#: What Git makes of a settings file by itself: its text says it all, as such a
#: listing follows no includes.
_listed: OrderedDict[str, tuple[_Entry, ...]] = OrderedDict()
_KEPT = 20_000


async def _gitlinks_of(repository: _Repository, run: Runner, options: list[str], env: Mapping[str, str]) -> tuple[str, ...]:
    index = repository.git_dir / "index"
    try:
        stat = await asyncio.to_thread(index.stat)
    except FileNotFoundError:
        return ()
    stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
    known = _gitlinks.get(str(index))
    if known is not None and known[0] == stamp:
        return known[1]
    rc, out, *_ = await run(["git", *options, "ls-files", "--stage", "-z", "--full-name", "--", ":/"],
                            str(repository.top), env=env)
    if rc != 0:
        raise SettingsUnreadable("git ls-files failed")
    links = tuple(_GITLINK.findall(out))
    _gitlinks[str(index)] = (stamp, links)
    while len(_gitlinks) > _KEPT:
        _gitlinks.popitem(last=False)
    return links


def _simple_settings(text: str) -> list[_Entry] | None:
    """The settings in *text*, or None unless every line is of the simplest kind."""
    entries: list[_Entry] = []
    section, name = "", None
    for line in text.split("\n"):
        if not line.strip(" \t"):
            continue
        if found := _SECTION_LINE.fullmatch(line):
            section, name = found[1].lower(), found[2]
        elif section and (found := _SETTING_LINE.fullmatch(line)):
            entries.append(_Entry(True, section, name, found[1].lower(), found[2]))
        else:
            return None
    return entries


async def _own_settings(git_dir: Path, run: Runner, cwd: str, env: Mapping[str, str]) -> list[_Entry] | None:
    """The settings a repository brings itself; None when they cannot be told."""
    entries: list[_Entry] = []
    for name in ("config", "config.worktree"):
        path = git_dir / name
        try:
            text = await asyncio.to_thread(_text_of, path)
        except FileNotFoundError:
            continue
        simple = None if text is None else _simple_settings(text)
        kept = None if text is None else hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()
        if simple is None and kept in _listed:
            simple = list(_listed[kept])
        if simple is None:
            rc, out, *_ = await run(["git", "config", "--file", str(path), "--list", "-z"], cwd, env=env)
            if rc != 0 or "\ufffd" in out:
                return None
            simple = [_entry("local", item) for item in out.split("\0")[:-1]]
            # Only what was read above: the file may have changed since.
            if kept is not None and await asyncio.to_thread(_text_of, path) == text:
                _listed[kept] = tuple(simple)
                while len(_listed) > _KEPT:
                    _listed.popitem(last=False)
        entries += simple
    return entries


def _of_git_lfs(entry: _Entry) -> bool:
    """Whether this is what `git lfs install --local` writes, letter for letter."""
    if entry.section != "filter" or entry.name != "lfs":
        return False
    known = _KNOWN_FILTERS["lfs"].get(entry.variable)
    return entry.value == known[0] if known else entry.variable == "required" and entry.value == "true"


def _starts_nothing(entry: _Entry, git_dir: Path, folder: Path, by_hand: bool) -> bool:
    if entry.key == "core.fsmonitor" and _BOOLEAN.fullmatch(entry.value or ""):
        return True  # Git's own, or none
    if entry.key in ("core.fsmonitor", "core.hookspath"):
        return not by_hand  # a read answers these for the inner ones too
    if not starts_nothing(entry.section, entry.variable):
        return False
    if entry.section == "core" and entry.variable == "worktree":
        return bool(entry.value) and (git_dir / str(entry.value)).resolve() == folder.resolve()
    return True


@dataclass
class _Inner:
    """What was found out about the repositories inside one."""
    links: tuple[str, ...] = ()
    not_looked: list[str] = field(default_factory=list)
    lfs: dict[str, _Entry] = field(default_factory=dict)


async def _look_through(
    repository: _Repository, run: Runner, options: list[str], env: Mapping[str, str],
    lfs_works: Callable[[], Awaitable[bool]] | None,
) -> _Inner:
    """Which of the repositories in *repository* a read may not go into: one
    with a setting not known to start nothing, one that cannot be told, one not
    reached in time, and one with such a repository further in. *lfs_works* is None for a command the
    user started, where nothing is answered for the inner ones."""
    inner = _Inner(await _gitlinks_of(repository, run, options, env))
    until = time.monotonic() + LOOK_THROUGH_SECONDS
    at_once = asyncio.Semaphore(_LOOKED_AT_ONCE)

    async def look(link: str) -> bool:
        """Whether a read may go into this one."""
        waiting = [(repository.top, link)]
        lfs: dict[str, _Entry] = {}
        while waiting:
            top, inside = waiting.pop()
            if time.monotonic() > until:
                return False
            folder = top / inside
            try:
                git_dir = None if "\ufffd" in inside else await asyncio.to_thread(_git_dir_of, folder)
                if git_dir is None:
                    # Nothing there, as before `git submodule update`, or unclear.
                    if "\ufffd" in inside or os.path.lexists(folder / ".git"):
                        return False
                    continue
                entries = None if (git_dir / "commondir").exists() else await _own_settings(
                    git_dir, run, str(repository.top), env)
                if entries is None or lfs_works is None and any(
                    os.path.lexists(git_dir / "hooks" / name) for name in ("post-index-change", "post-index-change.exe")
                ):
                    return False
                for entry in entries:
                    if lfs_works is not None and _of_git_lfs(entry) and await lfs_works():
                        lfs[entry.key] = entry
                    elif not _starts_nothing(entry, git_dir, folder, by_hand=lfs_works is None):
                        return False
                waiting += [(folder, one) for one in await _gitlinks_of(_Repository(git_dir, folder), run, options, env)]
            except (OSError, ValueError, SettingsUnreadable):
                return False
        inner.lfs.update(lfs)
        return True

    async def in_turn(link: str) -> bool:
        async with at_once:
            return await look(link)

    fine = await asyncio.gather(*(in_turn(link) for link in inner.links))
    inner.not_looked = [link for link, one in zip(inner.links, fine) if not one]
    return inner


async def _names_of(
    repository: _Repository, links: Sequence[str], run: Runner, env: Mapping[str, str], entries: list[_Entry]
) -> dict[str, str] | None:
    """What .gitmodules calls these, for Git to be told about each by itself,
    and what it is to be told: "dirty", or "all" where that is what is set in
    *entries* or there. None when one has no name, or it is not certain."""
    if any(e.section == "submodule" and e.variable == "path" for e in entries):
        return None
    modules = repository.top / ".gitmodules"
    if modules.is_symlink() or not modules.is_file():
        return None
    # Git takes no notice of the file while it is in conflict.
    rc, out, *_ = await run(
        ["git", *_QUIET, "ls-files", "--stage", "-z", "--", ":(top,literal).gitmodules"], str(repository.top), env=env)
    if rc != 0 or any(row.partition("\t")[0].split()[2:] != ["0"] for row in out.split("\0") if row):
        return None
    rc, out, *_ = await run(["git", "config", "--file", str(modules), "--list", "-z"], str(repository.top), env=env)
    if rc != 0 or "\ufffd" in out:
        return None
    modules_say = [_entry("local", item) for item in out.split("\0")[:-1]]
    paths = [(e.name, e.value) for e in modules_say if e.section == "submodule" and e.variable == "path"]
    ignored = {e.name: e.value for e in [*modules_say, *entries] if e.section == "submodule" and e.variable == "ignore"}
    names = {}
    for link in links:
        here = [name for name, path in paths if path == link]
        if len(here) != 1 or not here[0] or sum(name == here[0] for name, _ in paths) != 1:
            return None
        # What Git does not take for a name or a path, or could not be told.
        if ".." in re.split(r"[/\\]", here[0]) or link.startswith("-") or not here[0].isprintable():
            return None
        names[here[0]] = "all" if ignored.get(here[0]) == "all" else "dirty"
    return names


async def why_unreadable(cwd: str, run: Runner) -> str:
    """Why the settings for *cwd* cannot be read, so that no read runs there;
    "" when they can, or while none of this applies."""
    if not on() or not os.path.isdir(cwd):
        return ""
    try:
        await _read_entries(cwd, run)
    except SettingsUnreadable as reason:
        return str(reason)
    return ""


async def not_looked_paths(cwd: str, run: Runner, names: Sequence[str]) -> list[str]:
    """Where the repositories are that a read of *cwd* did not look into, by
    their *names* as `not_looked` gives them: the paths a status would list them
    under. Without those a status never lists for what is not committed in them,
    as the user or the project has set. The names themselves when that cannot
    be told."""
    env = reading_env()
    repository = await _repository_of(cwd, run, env)
    if repository is None:
        return list(names)
    try:
        links = await _gitlinks_of(repository, run, list(_QUIET), env)
        entries = await _read_entries(cwd, run)
    except (OSError, SettingsUnreadable):
        return list(names)
    modules = repository.top / ".gitmodules"
    said: list[_Entry] = []
    if modules.is_file() and not modules.is_symlink():
        rc, out, *_ = await run(["git", "config", "--file", str(modules), "--list", "-z"], str(repository.top), env=env)
        said = [_entry("local", item) for item in out.split("\0")[:-1]] if rc == 0 else []
    called = {e.value: e.name for e in said if e.section == "submodule" and e.variable == "path"}
    ignored = {e.name: e.value for e in [*said, *entries] if e.section == "submodule" and e.variable == "ignore"}
    usually = next((e.value for e in reversed(entries) if e.key == "diff.ignoresubmodules"), None)
    return [
        link for link in links
        if cleaned(link) in names
        and ignored.get(called.get(link, ""), usually) not in ("all", "dirty")
        # One that is not there, as before `git submodule update`, has no changes.
        and ("\ufffd" in link or os.path.lexists(repository.top / link / ".git"))
    ]


NAMES_SHOWN = 5


def cleaned(name: str) -> str:
    """*name*, which the project chose, as one short line of visible text."""
    from .channels.redact import redact_outgoing

    text = "".join("?" if unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") else c for c in name)
    text = redact_outgoing(text)
    return text if len(text) <= 80 else text[:79] + "…"


def names_shown(names: Iterable[str]) -> str:
    """A few of the *names* and how many more there are, for a sentence."""
    names = list(names)
    more = f" (+{len(names) - NAMES_SHOWN})" if len(names) > NAMES_SHOWN else ""
    return ", ".join(cleaned(name) for name in names[:NAMES_SHOWN]) + more


# ── the command ──────────────────────────────────────────────────────────────

def _subcommand_at(args: Sequence[str]) -> int:
    at = 1
    while at < len(args) and args[at].startswith("-"):
        at += 2 if args[at] in ("-c", "-C") else 1
    return at


async def for_reading(
    args: Sequence[str], cwd: str, run: Runner, env: Mapping[str, str] | None = None,
    not_looked: list[str] | None = None, filters_off: list[str] | None = None,
) -> tuple[list[str], dict[str, str]]:
    """*args* and the environment to run them with, for a read. Raises
    SettingsUnreadable when the settings cannot be told.

    *not_looked* takes the repositories inside this one that the read will not
    look into: what is not committed there is then missing from the answer, and
    whoever shows it has to say so. *filters_off* takes the names of the filters
    that will not run, or run as the user's own of that name: files that go
    through one do not read as Git would store them."""
    if not on():
        return list(args), dict(os.environ if env is None else env)
    env = reading_env(env)
    at = _subcommand_at(args)
    subcommand = args[at] if at < len(args) else ""
    looks_inside = subcommand in ("diff", "status") and "--no-index" not in args
    repository: _Repository | None = None
    if looks_inside:
        finding = asyncio.create_task(_repository_of(cwd, run, env))
        try:
            entries = await _read_entries(cwd, run)
        finally:
            repository = await finding
    else:
        entries = await _read_entries(cwd, run)
    users: dict[str, str | None] = {e.key: e.value for e in entries if not e.of_project}
    projects: dict[str, _Entry] = {e.key: e for e in entries if e.of_project}
    options: list[str] = []

    def put(key: str, value: str | None) -> None:
        # `-c name=value` ends the name at the first "=", and the name of a
        # filter may hold one. An older Git refuses the other form, and then
        # does not run at all.
        if "=" in key:
            variable = f"NAVIDE_GIT_SETTING_{len(options)}"
            env[variable] = value or ""
            options.append(f"--config-env={key}={variable}")
        else:
            options.extend(["-c", key if value is None else f"{key}={value}"])

    if not looks_inside and any(e.name in _KNOWN_FILTERS or e.name in _KNOWN_TEXTCONV for e in projects.values()):
        repository = await _repository_of(cwd, run, env)

    monitor = projects.get("core.fsmonitor")
    if monitor is not None and _BOOLEAN.fullmatch(monitor.value or ""):
        put("core.fsmonitor", monitor.value)  # Git's own, or none
    else:
        put("core.fsmonitor", users.get("core.fsmonitor", "false"))
    put("core.hooksPath", users.get("core.hookspath", os.devnull))
    put("log.showSignature", "false")  # its lines are not read, and it runs a program

    async def program(name: str) -> str | None:
        rc, out, *_ = await run(["git", "--exec-path"], cwd)
        return await asyncio.to_thread(_program, name, repository, out.strip()) if rc == 0 else None

    lfs_extended = any(e.section == "lfs" and (e.name or "").lower().split(".")[0] == "extension" for e in projects.values())
    skipped: tuple[str, ...] = ()
    skipped_by_name: dict[str, str] | None = {}
    if looks_inside:
        elsewhere = any(os.environ.get(name) for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"))
        if elsewhere or repository is None:
            # A command that needs a working tree fails by itself without one.
            rc, out, *_ = await run(["git", *options, "ls-files", "--stage", "-z", "--full-name", "--", ":/"], cwd, env=env)
            skipped, skipped_by_name = tuple(_GITLINK.findall(out)) if rc == 0 else (), None
        else:
            usual = not lfs_extended and all(_of_git_lfs(e) for e in projects.values() if e.section == "filter" and e.name == "lfs")

            installed_lfs: asyncio.Task[str | None] | None = None

            async def lfs_works() -> bool:
                nonlocal installed_lfs
                if usual and installed_lfs is None:
                    installed_lfs = asyncio.create_task(program("git-lfs"))
                return installed_lfs is not None and await installed_lfs is not None

            inner = await _look_through(repository, run, options, env, lfs_works)
            skipped = tuple(inner.not_looked)
            # Given below for the inner ones too: what is given to the outer
            # command counts there before their own.
            projects = {**inner.lfs, **projects}
            if skipped:
                skipped_by_name = await _names_of(repository, skipped, run, env, entries)
                if skipped_by_name is None:
                    skipped = inner.links  # then no one is looked into

    drivers = {(e.section, e.name): None for e in projects.values() if e.name is not None and e.section in ("filter", "hook")}
    if lfs_extended:
        # Git LFS runs these itself, wherever it was set up.
        drivers.update({("filter", e.name): None for e in entries if e.section == "filter" and e.name is not None and "lfs" in (e.value or "")})
    another = False
    for section, name in drivers:
        if section == "hook":
            put(f"hook.{name}.enabled", "false")
            continue
        emptied = other = False  # than the filter Git itself would run
        for variable in ("clean", "smudge", "process"):
            key = f"filter.{name}.{variable}"
            if key not in projects and not lfs_extended:
                # Not to be written needlessly: with an empty `process` git
                # no longer looks at `clean`.
                continue
            value = users.get(key) or ""
            gits = (projects[key].value if key in projects else value) or ""
            known = _KNOWN_FILTERS.get(name, {}).get(variable)
            if not value and known and key in projects and projects[key].value == known[0]:
                installed = await program(known[1])
                value = installed + known[2] if installed else ""
                gits = value or gits
            if lfs_extended and "lfs" in value:
                value = ""
            if value or key in projects or key in users:
                put(key, value)
                emptied = emptied or not value
            other = other or variable != "smudge" and value != gits
        # Git gives up on a needed filter that is empty.
        needed = f"filter.{name}.required"
        put(needed, "false" if emptied else users.get(needed, "false"))
        another = another or other
        if (emptied or other) and filters_off is not None:
            filters_off.append(name or "")
    if another:
        # A diff or a status writes down which files it found unchanged. With
        # another filter, or none, that may be one Git would store otherwise,
        # and `git add` then leaves it as it is.
        put("diff.autoRefreshIndex", "false")
        env["GIT_OPTIONAL_LOCKS"] = "0"

    flags: list[str] = []
    if subcommand in ("diff", "show", "blame"):
        no_external = no_textconv = False
        for key, entry in projects.items():
            if entry.section != "diff":
                continue
            if entry.variable == "external" and entry.name is None or entry.variable == "command" and entry.name is not None:
                if users.get(key):
                    put(key, users[key])
                else:
                    no_external = True
            elif entry.variable == "textconv" and entry.name is not None:
                known = _KNOWN_TEXTCONV.get(entry.name)
                installed = await program(known[1]) if known and entry.value == known[0] else None
                if users.get(key):
                    put(key, users[key])
                elif installed and known:
                    put(key, installed + known[2])
                else:
                    no_textconv = True
        # An empty name is not "none" to every version of Git; these are.
        flags += ["--no-ext-diff"] if no_external and subcommand != "blame" else []
        flags += ["--no-textconv"] if no_textconv else []
    if skipped_by_name is None:
        flags.append("--ignore-submodules=dirty")
    for name, ignore in (skipped_by_name or {}).items():
        put(f"submodule.{name}.ignore", ignore)
    if skipped or skipped_by_name is None or subcommand == "show":
        # Not to show what is in them, with the ways they set for it: `show` was
        # not looked through for that.
        put("diff.submodule", "short")
    if not_looked is not None:
        not_looked += [cleaned(link) for link in skipped if cleaned(link) not in not_looked]
    if subcommand == "status" and any(
        e.section == "extensions" and e.variable == "partialclone" or e.section == "remote" and e.variable == "promisor"
        for e in projects.values()
    ):
        # Telling a rename reads contents a partial clone may not have.
        flags.append("--no-renames")
    return [args[0], *options, *args[1:at], *args[at:at + 1], *flags, *args[at + 1:]], env


async def without_missing(args: Sequence[str], cwd: str, run: Runner, run_with_input: Runner) -> tuple[list[str], list[str], int]:
    """The `git diff` *args* without the files whose contents a partial clone
    has not downloaded, which those are, and how many files stay.

    For a diff that failed: one such file fails the whole of it."""
    if not on():
        return list(args), [], 0
    at = _subcommand_at(args)
    # Without the last look git takes at a file of the same size, which reads
    # the very contents that may be missing.
    listing = [args[0], "-c", "diff.autoRefreshIndex=false", *args[1:at + 1], "--raw", "-z", "--no-abbrev", "--no-renames", *args[at + 1:]]
    listing, env = await for_reading(listing, cwd, run)
    rc, out, *_ = await run(listing, cwd, env=env)
    if rc != 0:
        return list(args), [], 0
    # ":<mode> <mode> <object> <object> <letter>", then the path
    fields = out.split("\0")
    changes = [(fields[i].split(), fields[i + 1]) for i in range(0, len(fields) - 1, 2)]
    objects = {
        name for row, _ in changes for mode, name in ((row[0][1:], row[2]), (row[1], row[3]))
        if set(name) != {"0"} and mode != "160000"
    }
    if not objects:
        return list(args), [], len(changes)
    command, env = await for_reading(["git", "cat-file", "--batch-check"], cwd, run)
    rc, out, *_ = await run_with_input(command, cwd, "".join(f"{name}\n" for name in sorted(objects)), env=env)
    missing = {line.split()[0] for line in out.splitlines() if line.endswith(" missing")}
    left_out = [path for row, path in changes if row[2] in missing or row[3] in missing]
    return (
        [*args, "--", ":/", *(f":(top,exclude,literal){path}" for path in left_out)] if left_out else list(args),
        left_out,
        len(changes) - len(left_out),
    )


async def _kept_out(cwd: str, run: Runner) -> tuple[_Repository, list[str]] | None:
    """The repository at *cwd* and those inside it that a read does not look
    into, for a command the user started. None where that says nothing."""
    if not on() or any(os.environ.get(name) for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")):
        return None
    repository = await _repository_of(cwd, run, reading_env())
    if repository is None:
        return None
    try:
        inner = await _look_through(repository, run, list(_QUIET), reading_env(), None)
    except SettingsUnreadable:
        return None
    return (repository, inner.not_looked) if inner.not_looked else None


async def _refuses_one_without_a_commit(run: Runner) -> bool:
    """Whether the Git in use gives up on an add where a repository inside has
    something staged but no commit yet. Not every version does, so it is asked,
    with an example of our own and nobody's settings; True when it cannot be.
    Not kept: this is rare, and Git may be updated while Navide runs."""
    try:
        with tempfile.TemporaryDirectory(prefix="navide-git-", ignore_cleanup_errors=True) as folder:
            inner = Path(folder, "inner")
            head = inner / ".git" / "HEAD"
            for one in (inner.parent, inner):
                (one / ".git" / "objects").mkdir(parents=True)
                (one / ".git" / "refs").mkdir()
                (one / ".git" / "HEAD").write_text("ref: refs/heads/none\n", encoding="utf-8")
            (inner / "file").write_text("", encoding="utf-8")
            nothing = Path(folder, "nothing")
            nothing.write_text("", encoding="utf-8")
            env = {name: value for name, value in reading_env().items() if not name.startswith("GIT_CONFIG")}
            env |= {"GIT_CONFIG_GLOBAL": str(nothing), "GIT_CONFIG_NOSYSTEM": "1"}
            for version, args in (
                ("ref: refs/heads/none", ["-C", "inner", "add", "file"]),
                ("1" * 40, ["add", "inner"]),
                ("ref: refs/heads/none", ["add", "--dry-run", "inner"]),
            ):
                head.write_text(version + "\n", encoding="utf-8")
                rc, *_ = await run(["git", *_QUIET, *args], folder, env=env)
                if rc != 0:
                    return True
            return False
    except OSError:
        return True


async def for_adding(args: Sequence[str], cwd: str, run: Runner) -> tuple[list[str], str]:
    """The `git add` *args*, which the user started, without a look into the
    repositories inside that a read does not look into either; and what Git
    would say when it could not add one of them.

    Git looks into one only while it is at the version already recorded or has
    no version yet. In both cases there is nothing of it to add; one without a
    version that has something staged some versions of Git refuse."""
    args = list(args)
    kept_out = await _kept_out(cwd, run)
    if kept_out is None:
        return args, ""
    repository, links = kept_out
    env = reading_env()
    named = args[args.index("--") + 1:] if "--" in args else [":/"]
    rc, out, *_ = await run(["git", *_QUIET, "ls-files", "--stage", "-z", "--full-name", "--", *named], cwd, env=env)
    if rc != 0:
        return args, ""
    recorded = {path: row.split()[1:] for row, _, path in (line.partition("\t") for line in out.split("\0")) if path}

    async def version(link: str) -> str | None:
        """What is checked out there; "" when nothing is yet, None when Git cannot tell."""
        folder = str(repository.top / link)
        rc, out, *_ = await run(["git", "-C", folder, "rev-parse", "--verify", "HEAD"], cwd, env=env)
        if rc == 0:
            return out.strip()
        rc, out, *_ = await run(["git", "-C", folder, "symbolic-ref", "-q", "HEAD"], cwd, env=env)
        return "" if rc == 0 else None

    links = [link for link in links if link in recorded]
    at_once = asyncio.Semaphore(_LOOKED_AT_ONCE)

    async def in_turn(link: str) -> str | None:
        async with at_once:
            return await version(link)

    versions = dict(zip(links, await asyncio.gather(*(in_turn(link) for link in links))))
    refuses: bool | None = None
    for link in [link for link, one in versions.items() if one == "" and recorded[link][1:] == ["0"]]:
        rc, out, *_ = await run(["git", *_QUIET, "-C", str(repository.top / link), "ls-files", "-z"], cwd, env=env)
        if rc == 0 and out and refuses is None:
            refuses = await _refuses_one_without_a_commit(run)
        if rc == 0 and not (out and refuses):
            versions[link] = recorded[link][0]
        else:
            return args, f"error: '{link}' does not have a commit checked out\nfatal: updating files failed"
    left = [f":(top,exclude,literal){link}" for link, one in versions.items() if recorded[link] == [one, "0"]]
    return [*args, *([] if "--" in args else ["--", ":/"]), *left] if left else args, ""


async def for_committing(args: Sequence[str], cwd: str, run: Runner) -> tuple[list[str], dict[str, str] | None]:
    """The `git commit` *args*, which the user started. With nothing staged Git
    says what else there is; then without a look into the repositories inside
    that a read does not look into either."""
    args = list(args)
    kept_out = await _kept_out(cwd, run)
    if kept_out is None:
        return args, None
    repository, links = kept_out
    env = reading_env()
    rc, *_ = await run(
        ["git", *_QUIET, "diff", "--cached", "--quiet", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty"], cwd, env=env)
    if rc != 0:
        return args, None
    entries = await _read_entries(cwd, run)
    names = await _names_of(repository, links, run, env, entries)
    options: list[str] = []
    if names is None:
        # Those without a name take this one, and the rest may have their own.
        options = ["-c", "diff.ignoreSubmodules=dirty"]
        rc, out, *_ = await run(["git", "config", "--file", str(repository.top / ".gitmodules"), "--list", "-z"], cwd, env=env)
        entries += [_entry("local", item) for item in out.split("\0")[:-1]] if rc == 0 else []
        names = {e.name: "dirty" for e in entries if e.section == "submodule" and e.name}
    given = dict(os.environ)
    for number, (name, ignore) in enumerate(names.items()):
        given[f"NAVIDE_GIT_SETTING_{number}"] = ignore
        options.append(f"--config-env=submodule.{name}.ignore=NAVIDE_GIT_SETTING_{number}")
    return [args[0], *options, *args[1:]], given
