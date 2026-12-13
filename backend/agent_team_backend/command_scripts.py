"""The files a command line names, as far as the line itself tells.

Approving a pipeline command (``pipeline_command``) binds what these files
hold, so an edited script asks again. A line is split as a shell would at its
operators and followed through its ``cd``s. Where the line itself shows that
this is not all it runs, ``script_lock`` says why, and the window shows it next
to the files before the user approves.

Only files the line names: what a script imports or sources, what a folder
given as an argument holds, a program found through PATH and what a program
goes on to run by itself (``npm run build``) are not looked at, nor told of.
Nor is code that a tool takes in a way of its own (``npm exec -c``, ``make
--eval``, ``git -c core.pager=…``, ``sed``'s ``e``, a line for ``ssh``), a
function or an alias another file defines, or a pattern only a shell option
turns on. Where a line may or may not run something else, it is told of: a
reason too many costs a look, one too few an unread script.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import stat

from . import osplat

#: A file is locked below this size.
MAX_SCRIPT_BYTES = 4 * 1024 * 1024

#: Why the approval of a line does not lock all it runs (script_lock), for the
#: window to word: no file of the user's is named; a variable, a command
#: substitution or a wildcard names something; code or a module is given on
#: the line to an interpreter or a shell (-c, -e, -m); a file is too large or
#: cannot be read; the line cannot be split; a ``cd``, or a prefix such as
#: ``env -C``, leads to a folder that is not followed.
REASONS = ("none", "expands", "inline", "large", "unsplit", "folder")

#: How a compiled program starts (ELF, Mach-O, universal Mach-O). With a NUL in
#: its first bytes: a shell runs a file without one as a script.
_PROGRAM_MAGIC = (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe")

_OPERATORS = "();<>|&"
_OPERATOR_RE = re.compile(r"&>>|&>|>>|>\||>&|>\(|<\(|<<<|<<|<>|<&|&&|\|\||[;&|()<>]")
#: The word after one of these is written to, or read: no word of the command.
_WRITES = ("&>>", "&>", ">>", ">|", ">&", ">")
_READS = ("<", "<<", "<<<", "<>", "<&")
#: What a redirect may start with: 2>err, {fd}>out.
_DESCRIPTOR_RE = re.compile(r"(?:^|(?<=[\s();<>|&]))(?:\d+|\{[A-Za-z_]\w*\})$")
_OPENS = ("(", "<(", ">(")

#: Words in front of a command that leave it the command.
_KEYWORDS = frozenset(("if", "then", "elif", "else", "while", "until", "do", "{", "!"))
_WRAPPERS = frozenset(("env", "exec", "nohup", "time", "command", "builtin", "nice", "sudo", "call"))
#: Others that start the command given to them. And who only shows or looks for
#: its words, whatever they say.
_STARTERS = frozenset((
    "arch", "busybox", "caffeinate", "chroot", "chrt", "coproc", "doas", "ionice", "nocorrect", "noglob", "repeat",
    "setsid", "stdbuf", "strace", "taskset", "timeout", "gtimeout", "unbuffer", "xargs",
))
_SHOWS = frozenset(("echo", "printf", "grep", "egrep", "fgrep", "rg", "ag", "which", "type", "man"))
#: These take a line of shell as a word.
_TAKES_LINE = frozenset(("eval", "trap", "alias", "watch", "parallel"))
_FIND_RUNS = ("-exec", "-execdir", "-ok", "-okdir")
_CDS = ("cd", "chdir", "pushd", "popd")
_ASSIGNMENT_RE = re.compile(r"[A-Za-z_]\w*\+?=")

#: The options of a wrapper that take the next word, and those after which the
#: command runs in another folder: one-letter ones, then the long ones.
_WRAPPER_OPTIONS = {
    "env": ("uCSP", "C", ("--unset", "--chdir", "--split-string"), ("--chdir",)),
    "sudo": (
        "aCcDghpRrtTUu", "DRi",
        ("--chdir", "--chroot", "--close-from", "--command-timeout", "--group", "--host", "--other-user", "--prompt",
         "--role", "--type", "--user"),
        ("--chdir", "--chroot", "--login"),
    ),
    "nice": ("n", "", ("--adjustment",), ()),
    "exec": ("a", "", (), ()),
    "xargs": ("adEIJLnPRSs", "", ("--arg-file", "--delimiter", "--max-args", "--max-chars", "--max-procs"), ()),
}

#: env -S 'sh x.sh': a line of its own in one word.
_ENV_LINE_RE = re.compile(r"-[0iv]*S|--s")

_SHELL = r"r?(?:ba|z|da|a|k|mk|fi|c|tc|xon|o|y)?sh[\d.]*|elvish|nu"
#: These take code by an option, and run none that is piped to them.
_NO_STDIN = r"npx|bunx|n?vim?|emacs"

#: Who takes code or a module on the line, and the option it comes with, joined
#: to others or not (python3 -Ec, sh -ce, perl -lane): elsewhere -c, -e and -m
#: mean something else (git commit -m, grep -c).
_INTERPRETERS = tuple((re.compile(name, re.I), re.compile(option)) for name, option in (
    (_SHELL, r"-[A-Za-z]*[csC]|--(?:init-)?command"),
    (r"(?:i?python|pypy)[\d.]*w?|py", r"-[bBdEhiIOPqRsSuvVx\d.]*[cm]"),
    (r"node|nodejs|deno|bun|tsx|ts-node", r"-[ep]|--(?:eval|print)|eval$"),
    (r"perl[\d.]*", r"-(?![MmICDFx])[0-9A-Za-z]*[eE]"),
    (r"ruby[\d.]*", r"-(?![rICEKFWx])[0-9A-Za-z]*e"),
    (r"php[\d.]*", r"-[rRBE]|--(?:run|process-)"),
    (r"expect", r"-c"),
    (r"lua[\d.]*|osascript|rscript|r|julia|elixir|groovy|scala|swift|clojure|clj|bb", r"-[eE]|--(?:eval|expr)"),
    (r"powershell|pwsh", r"(?i:[-/](?:c|com[a-z]*|cwa|e|ec|enc[a-z]*)$)"),
    (_NO_STDIN, r"-c|--(?:call|cmd|eval|execute)|-eval|\+."),
))
#: Options that take no next word, where what follows one often has a -c.
_ALONE = ("-y", "--yes")
#: In place of a script: what is read from a pipe, what xargs or find fills in.
_FROM_ELSEWHERE_RE = re.compile(r"-|\{\}|/dev/(?:stdin|fd/\d+)|/proc/.*/fd/\d+")
_ASKS_VERSION_RE = re.compile(r"--version|--help|-V+|-[hv]")
_AWK_RE = re.compile(r"[gmn]?awk|original-awk")
#: awk starts a command from its program; || is an or.
_AWK_RUNS_RE = re.compile(r"system\s*\(|(?<!\|)\|(?!\|)")
#: These hand a line to a shell, whatever stands before it (su root -c …).
_HANDS_OVER_RE = re.compile(r"su|runuser|script|flock")
_HANDED_RE = re.compile(r"-[A-Za-z]*c$|--(?:session-)?command")

_BRACES_RE = re.compile(r"\{[^\s{}]*(?:,|\.\.)\S*\}")


def _windows() -> bool:
    return osplat.platform_id == "win32"


def _expands(command: str) -> bool:
    """Whether the shell puts something else in place of a part of the line: a
    variable, a command's output, the names a wildcard matches."""
    if _windows():
        return re.search(r"%[^%]+%|![^!]+!|[*?^]", command) is not None
    i, quoted = 0, False
    while i < len(command):
        c, after = command[i], command[i + 1 : i + 2]
        if c == "\\":
            i += 2
            continue
        if c == '"':
            quoted = not quoted
        elif c == "'" and not quoted:
            end = command.find("'", i + 1)
            if end < 0:
                return False  # unsplit says so
            i = end
        elif not quoted and (
            (c == "~" and re.match(r"~[-+\d]", command[i:i + 2]) and (i == 0 or command[i - 1] in " \t=:" + _OPERATORS))
            or (c == "<" and re.match(r"<\d*-\d*>", command[i:]))
        ):
            return True  # ~+, the folder the shell is in; <1-9>, zsh's
        elif c == "`" or (c == "$" and after and not after.isspace() and not (quoted and after == '"')):
            return True
        elif not quoted and (
            c in "*?" or (c == "[" and after not in ("", " ", "[")) or (c == "{" and _BRACES_RE.match(command, i))
        ):
            return True
        i += 1
    return False


def _shield(command: str) -> tuple[str, dict[int, str]]:
    """The line with each quoted or escaped operator replaced by a character
    it does not hold, and how to put them back (str.translate). shlex takes the
    quotes off, after which an operator in them looks like a real one. The
    descriptor in front of a redirect, 2>err, is left out: past here it would
    look like a word. Raises ValueError when the line holds every character."""
    free = [chr(c) for c in range(0xE000, 0xF900) if chr(c) not in command]
    if len(free) < len(_OPERATORS):
        raise ValueError("no character left to stand in for an operator")
    stand_in = dict(zip(_OPERATORS, free))
    windows = _windows()
    out, quote, i = [], "", 0
    while i < len(command):
        c = command[i]
        if c == "\\" and quote != "'" and not windows and i + 1 < len(command):
            out += [c, stand_in.get(command[i + 1], command[i + 1])]
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
            c = stand_in.get(c, c)
        elif c == '"' or (c == "'" and not windows):
            quote = c
        elif c in "<>":
            fd = _DESCRIPTOR_RE.search("".join(out[-64:]))
            if fd and fd[0] and (len(fd[0]) < 64 or len(out) == 64):
                del out[-len(fd[0]) :]
        out.append(c)
        i += 1
    return "".join(out), {ord(to): c for c, to in stand_in.items()}


def _split(command: str) -> tuple[list[str], dict[int, str]]:
    """The words and runs of operators of the line, quoted operators still
    replaced, and how to put those back (_shield). Raises ValueError."""
    windows = _windows()
    shielded, back = _shield(command)
    lexer = shlex.shlex(shielded, posix=not windows, punctuation_chars=_OPERATORS)
    lexer.whitespace_split = True
    lexer.commenters = ""
    if windows:
        lexer.quotes = '"'
    words = list(lexer)
    if windows:
        words = [w[1:-1] if len(w) > 1 and w[0] == w[-1] == '"' else w for w in words]
    return words, back


def _base(word: str) -> str:
    """The name of the program a word starts: 'env' for /usr/bin/env."""
    name = re.split(r"[/\\]", word)[-1]
    name = name[:-4] if name.lower().endswith(".exe") else name
    return name[1:] if name.startswith("=") else name  # zsh's =python3


def _wrapper_option(wrapper: str, word: str) -> tuple[bool, bool]:
    """Whether option ``word`` of ``wrapper`` makes its command run in another
    folder, and whether it takes the next word."""
    valued, moving, long_valued, long_moving = _WRAPPER_OPTIONS.get(wrapper, ("", "", (), ()))
    if word.startswith("--"):
        name, joined, _value = word.partition("=")
        if len(name) < 3:
            return False, False
        # A long option may be cut short (env --chd=sub).
        return any(o.startswith(name) for o in long_moving), not joined and any(o.startswith(name) for o in long_valued)
    for i, letter in enumerate(word[1:], 2):
        if letter in valued:
            return letter in moving, i == len(word)
        if letter in moving:
            return True, False
    return False, False


def _moves(words: list[str]) -> bool:
    """Whether one of the words starts the next in another folder, behind one
    that starts it: timeout 5 env -C sub sh x.sh."""
    for at, word in enumerate(words):
        wrapper = _base(word)
        if wrapper == "chroot" or wrapper in _CDS:
            return True
        at += 1
        while wrapper in _WRAPPER_OPTIONS and at < len(words) and words[at].startswith("-"):
            moves, takes_next = _wrapper_option(wrapper, words[at])
            if moves:
                return True
            at += 1 + takes_next
    return False


def _command_at(words: list[str], at: int, wrapper: str = "") -> int:
    """Where the command is from ``at`` on, past _WRAPPERS and their options."""
    while at < len(words):
        if _base(words[at]) in _WRAPPERS:
            wrapper = _base(words[at])
        elif wrapper and words[at].startswith("-"):
            at += _wrapper_option(wrapper, words[at])[1]
        elif not _ASSIGNMENT_RE.match(words[at]):
            break
        at += 1
    return at


def _runs_what_it_finds(words: list[str]) -> bool:
    """Whether the name of a command is filled in: by find (-exec sudo {}), or
    by xargs with what stands for a name it reads (-I F ./F.sh)."""
    finds = "find" in map(_base, words)
    for at, word in enumerate(words):
        marks = ["{}"] if finds and word in _FIND_RUNS else []
        command = _command_at(words, at + 1, "xargs" if _base(word) == "xargs" else "")
        if _base(word) == "xargs":
            options = words[at + 1 : command]
            for option, after in zip(options, [*options[1:], ""]):
                if given := re.match(r"-[0oprtx]*[IJ](.*)", option):
                    marks.append(given[1] or after)
                elif given := re.match(r"(?:-[0oprtx]*i|--replace=?)(.*)", option):
                    marks.append(given[1] or "{}")
        if any(mark and mark in name for mark in marks for name in words[command : command + 1]):
            return True
    return False


def _reads_scripts(name: str) -> bool:
    """A shell or an interpreter that runs what it is fed."""
    return any(n.fullmatch(name) for n, _ in _INTERPRETERS) and not re.fullmatch(_NO_STDIN, name, re.I)


def _xargs_runs(words: list[str]) -> bool:
    """Whether xargs starts a shell or an interpreter: which script it runs
    comes from what is read (xargs sh <names, xargs -I F sh F.sh)."""
    started = False
    for word in words:
        name = _base(word)
        started = started or name == "xargs"
        if name in _SHOWS:
            return False
        if started and _reads_scripts(name):
            return True
    return False


def _given_code(words: list[str]) -> bool:
    """Whether code or a module to run is given on the line: to the command or
    to one it starts (timeout 5 python3 -c …). Not what comes after a script:
    that is the script's. A word after an option may be that option's, so the
    search goes on past it: rather said once too often than not at all."""
    for at, word in enumerate(words):
        name = _base(word)
        if _HANDS_OVER_RE.fullmatch(name) and any(_HANDED_RE.match(w) for w in words[at + 1 :]):
            return True
        if name == "git" and any(a == "-c" and "!" in b for a, b in zip(words[at + 1 :], words[at + 2 :])):
            return True  # an alias that is a line of shell
        if _AWK_RE.fullmatch(name) and any(
            _AWK_RUNS_RE.search(w) for before, w in zip(words[at:], words[at + 1 :])
            if before not in ("-F", "-v") and not w.startswith("-F")
        ):
            return True
        option = next((o for n, o in _INTERPRETERS if n.fullmatch(name)), None)
        after_option = False
        for given in words[at + 1 :] if option else ():
            if option.match(given) or _FROM_ELSEWHERE_RE.fullmatch(given):
                return True
            is_option = given.startswith(("-", "+"))
            if not is_option and not after_option:
                break
            after_option = is_option and given not in _ALONE
    return False


class _Reader:
    """Follows one line, segment by segment (script_lock)."""

    def __init__(self, folder: str) -> None:
        self.files: dict[str, str] = {}
        self.why: set[str] = set()
        #: The folders the next words may be relative to: one, unless a ``cd``
        #: may or may not have run; none once one cannot be followed.
        self.folders = [folder]
        self.outer: list[list[str]] = []
        self.before = ""
        #: Every segment of this && chain so far was a cd that is taken.
        self.certain = True
        #: In a function's definition: the { open in it. Else None.
        self.body: int | None = None

    def follow(self, command: str) -> None:
        words: list[str] = []
        read: list[bool] = []
        redirect = ""
        tokens, back = _split(command)
        for token in tokens:
            if not token or token.strip(_OPERATORS):
                word = token.translate(back)
                if not redirect:
                    words.append(word)
                elif redirect in _READS:
                    self.word(word, runs=False)
                    read.append(redirect in ("<", "<>") and not word.startswith("/dev/"))
                redirect = ""
                continue
            for op in _OPERATOR_RE.findall(token):
                redirect = op if op in _WRITES or op in _READS else ""
                if redirect:
                    continue
                if op == "(" and not token.startswith("()") and not _windows() and not all(
                    w in _KEYWORDS or _base(w) in _WRAPPERS or _ASSIGNMENT_RE.match(w) for w in words
                ):
                    self.why.add("expands")  # zsh: sh x(1|2).sh, x.sh(.)
                self.segment(words, op, read)
                if token.startswith("()") and op == "(" and words:
                    self.body = self.body or 0  # f() {
                words, read = [], []
        self.segment(words, "", read)

    def segment(self, words: list[str], after: str, read: list[bool]) -> None:
        if words:
            # Only from files: zsh reads a pipe or a <<< next to one too.
            is_cd = self.command(words, after, bool(read) and all(read) and self.before != "|")
            self.certain = self.certain and is_cd
        if after in (";", *_OPENS) or (after == "&" and _windows()):
            self.certain = True
        elif after in ("||", "|", "&", ")"):
            self.certain = False
        if after in _OPENS:
            self.outer.append(self.folders)
        elif after == ")" and self.outer:
            self.folders = self.outer.pop()
        self.before = after

    def command(self, words: list[str], after: str, reads: bool) -> bool:
        """One command of the line, ``reads`` if from a file; whether it was a
        ``cd``."""
        at, keyword, moved, asks = 0, False, False, False
        if words[0] == "function":
            self.body = self.body or 0
        defines = self.body is not None
        if self.body is not None:
            self.body += words.count("{") - (words[0] == "}")
            if self.body <= 0:
                self.body = None
        wrapper = ""
        while at < len(words):
            word = words[at]
            if word in _KEYWORDS:
                keyword = True
            elif word == "function":  # function f { eval …; }
                keyword = True
                at += 1
            elif _base(word) in _WRAPPERS:
                wrapper = _base(word)
            elif wrapper and word.startswith("-"):
                moves, takes_next = _wrapper_option(wrapper, word)
                moved = moved or moves
                if wrapper == "env" and _ENV_LINE_RE.match(word):
                    self.why.add("inline")
                asks = asks or (wrapper == "command" and "v" in word.lower())
                at += takes_next
            elif not _ASSIGNMENT_RE.match(word):
                break
            at += 1
        name = re.split(r"[/\\]", words[at])[-1] if at < len(words) else ""
        if (name.lower() if _windows() else name) in _CDS:
            self.change(name.lower(), words[at + 1 :], keyword, after)
            if defines:
                self.why.add("folder")  # where it leaves depends on its calls
            return True
        rest = words[at + 1 :]
        if (
            _given_code(words[at:])
            or _xargs_runs(words[at:])
            or (name in _TAKES_LINE and rest[:1] not in ([], ["-"], [""]))
            or (not asks and not reads and self.waits(words[at:]))
        ):
            self.why.add("inline")
        find = "find" in map(_base, words[at:])
        if _runs_what_it_finds(words[at:]):
            self.why.add("expands")
        moved = moved or (find and ("-execdir" in rest or "-okdir" in rest))
        here = self.folders
        behind = name not in _SHOWS and _moves(rest)
        if moved or behind or name == "chroot":
            self.why.add("folder")
        if moved or (behind and name in _STARTERS and not any(_base(w) in _CDS for w in rest)) or name == "chroot":
            self.folders = []  # a relative name is not of this folder
        for i, word in enumerate(words):
            self.word(word, runs=i <= at)
            if "=" in word:  # --script=qc.py
                self.word(word.split("=", 1)[1], runs=False)
        self.folders = here
        return False

    def waits(self, words: list[str]) -> bool:
        """Whether this is a shell or an interpreter given no script, which
        runs what it is fed: by a pipe, <<<, <(…), from around it ((sh) <<<
        …). Behind one of _STARTERS too: it may come from there (xargs sh)."""
        for at, word in enumerate(words):
            name, given = _base(word), words[at + 1 :]
            if name in (".", "source") and not at and (not given or _FROM_ELSEWHERE_RE.fullmatch(given[0])):
                return True
            if _reads_scripts(name):
                shell = re.fullmatch(_SHELL, name) is not None
                if any(w in ("--version", "--help") or (not shell and _ASKS_VERSION_RE.fullmatch(w)) for w in given):
                    return False
                # After an option it may be the option's (bash -o pipefail).
                return not any(
                    not w.startswith(("-", "+")) and (not before.startswith("-") or before in _ALONE or self.there(w))
                    for before, w in zip([""] + given, given)
                )
            if _base(words[0]) not in _STARTERS:
                return False
        return False

    def there(self, name: str) -> bool:
        path = os.path.expanduser(name)
        return "\0" not in path and any(os.path.exists(os.path.join(f, path)) for f in self.folders or ["/"])

    def change(self, name: str, words: list[str], keyword: bool, after: str) -> None:
        to = [w for w in words if not (w == "--" or re.fullmatch(r"-[LPqsn]+", w) or (_windows() and w.lower() == "/d"))]
        found: list[str] = []
        if name != "popd" and len(to) <= 1 and to != ["-"] and (to or name != "pushd"):
            there = os.path.expanduser(to[0] if to else "~")
            for folder in self.folders:
                path = os.path.normpath(os.path.join(folder, there))
                if os.path.isdir(path) and path not in found:
                    found.append(path)
        if not found:
            self.why.add("folder")
        # In a pipe or the background it may run in a shell of its own.
        aside = after == "|" or self.before == "|" or (after == "&" and not _windows())
        taken = not keyword and not aside and self.certain and self.before != "||"
        self.folders = found if taken else [*found, *(f for f in self.folders if f not in found)]

    def word(self, word: str, runs: bool) -> None:
        path = os.path.expanduser(word)
        if not path or "\0" in path:
            return
        for folder in [""] if os.path.isabs(path) else self.folders:
            self.file(os.path.join(folder, path), runs)

    def file(self, path: str, runs: bool) -> None:
        try:
            real = os.path.realpath(path)
            info = os.stat(real)
        except (OSError, ValueError):
            return
        if not stat.S_ISREG(info.st_mode) or real in self.files:
            return
        try:
            with open(real, "rb") as fh:
                content = fh.read(16)
                if runs and _program(real, content):
                    return
                content += fh.read(MAX_SCRIPT_BYTES)
        except OSError:
            self.why.add("large")
            return
        if len(content) >= MAX_SCRIPT_BYTES:
            self.why.add("large")
            return
        self.files[real] = hashlib.sha256(content).hexdigest()


def _program(real: str, start: bytes) -> bool:
    """A compiled program: an interpreter or a tool, not a script of the
    user's (an update of python3 is no change to what was approved). On Windows
    only one of the system's or an installed one."""
    if _windows():
        roots = [os.environ.get(k, "") for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)")]
        return start.startswith(b"MZ") and any(
            r and os.path.normcase(real).startswith(os.path.normcase(r) + os.sep) for r in roots
        )
    return start.startswith(_PROGRAM_MAGIC) and b"\0" in start


def script_lock(command: str, folder: str) -> tuple[dict[str, str], list[str]]:
    """({realpath: sha256} of each file the line names, the REASONS for which
    approving it does not lock all it runs). A file the line writes to (``>``)
    is not one; one given as an argument is, whatever the command does with it.
    The program a command starts is left out when it is a compiled one."""
    reader = _Reader(folder)
    try:
        reader.follow(command)
    except ValueError:
        return {}, ["unsplit"]
    if _expands(command):
        reader.why.add("expands")
    if not reader.files and not reader.why:
        reader.why.add("none")
    return reader.files, [r for r in REASONS if r in reader.why]
