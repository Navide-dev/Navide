"""The files a command line names, as far as the line itself tells.

Approving a pipeline command (``pipeline_command``) binds what these files
hold, so an edited script asks again. A line is split as a shell would at its
operators and followed through its ``cd``s. Where the line itself shows that
this is not all it runs, ``script_lock`` says why, and the window shows it next
to the files before the user approves.

Only files the line names: what a script imports or sources, what a folder
given as an argument holds, a program found through PATH and what a program
goes on to run by itself (``npm run build``) are not looked at, nor told of.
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
#: The word after one of these is written to, not run.
_WRITES = ("&>>", "&>", ">>", ">|", ">&", ">")
_READS = ("<", "<<", "<<<", "<>", "<&")
_OPENS = ("(", "<(", ">(")

#: Words in front of a command that leave it the command.
_KEYWORDS = frozenset(("if", "then", "elif", "else", "while", "until", "do", "{", "!"))
_WRAPPERS = frozenset(("env", "exec", "nohup", "time", "command", "builtin", "nice", "sudo", "call"))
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
}

#: env -S 'sh x.sh': a line of its own in one word.
_ENV_LINE_RE = re.compile(r"-[0iv]*S|--s")

#: Who takes code or a module on the line, and the option it comes with, joined
#: to others or not (python3 -Ec, sh -ce, perl -lane): elsewhere -c, -e and -m
#: mean something else (git commit -m, grep -c).
_INTERPRETERS = tuple((re.compile(name, re.I), re.compile(option)) for name, option in (
    (r"(?:ba|z|da|a|k|mk|fi|c|tc)?sh[\d.]*", r"-[A-Za-z]*c|--command"),
    (r"(?:python|pypy)[\d.]*w?|py", r"-[bBdEhiIOPqRsSuvVx\d.]*[cm]"),
    (r"node|nodejs|deno|bun", r"-[ep]|--(?:eval|print)|eval$"),
    (r"perl[\d.]*", r"-(?![MmICDFx])[0-9A-Za-z]*[eE]"),
    (r"ruby[\d.]*", r"-(?![rICEKFWx])[0-9A-Za-z]*e"),
    (r"php[\d.]*", r"-[rRBE]|--(?:run|process-)"),
    (r"lua[\d.]*|osascript|rscript|julia|elixir|groovy|scala|swift|clojure|clj|bb", r"-[eE]|--(?:eval|expr)"),
    (r"powershell|pwsh", r"(?i:[-/](?:c|com[a-z]*|cwa|e|ec|enc[a-z]*)$)"),
))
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
    quotes off, after which an operator in them looks like a real one."""
    free = (chr(c) for c in range(0xE000, 0xF900) if chr(c) not in command)
    stand_in = {c: next(free) for c in _OPERATORS}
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
    return name[:-4] if name.lower().endswith(".exe") else name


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


def _given_code(words: list[str]) -> bool:
    """Whether code or a module to run is given on the line: to the command or
    to one it starts (timeout 5 python3 -c …). Not what comes after a script:
    that is the script's. A word after an option may be that option's, so the
    search goes on past it: rather said once too often than not at all."""
    for at, word in enumerate(words):
        name = _base(word)
        if _HANDS_OVER_RE.fullmatch(name) and any(_HANDED_RE.match(w) for w in words[at + 1 :]):
            return True
        option = next((o for n, o in _INTERPRETERS if n.fullmatch(name)), None)
        after_option = False
        for given in words[at + 1 :] if option else ():
            if option.match(given):
                return True
            is_option = given.startswith(("-", "+"))
            if not is_option and not after_option:
                break
            after_option = is_option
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

    def follow(self, command: str) -> None:
        words: list[str] = []
        target = False
        tokens, back = _split(command)
        for token in tokens:
            if not token or token.strip(_OPERATORS):
                if not target:
                    words.append(token.translate(back))
                target = False
                continue
            for op in _OPERATOR_RE.findall(token):
                target = op in _WRITES
                if op in _WRITES or op in _READS:
                    continue
                self.segment(words, op)
                words = []
        self.segment(words, "")

    def segment(self, words: list[str], after: str) -> None:
        if words:
            is_cd = self.command(words, after)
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

    def command(self, words: list[str], after: str) -> bool:
        """One command of the line; whether it was a ``cd``."""
        at, keyword, moved = 0, False, False
        wrapper = ""
        while at < len(words):
            word = words[at]
            if word in _KEYWORDS:
                keyword = True
            elif _base(word) in _WRAPPERS:
                wrapper = _base(word)
            elif wrapper and word.startswith("-"):
                moves, takes_next = _wrapper_option(wrapper, word)
                moved = moved or moves
                if wrapper == "env" and _ENV_LINE_RE.match(word):
                    self.why.add("inline")
                at += takes_next
            elif not _ASSIGNMENT_RE.match(word):
                break
            at += 1
        name = re.split(r"[/\\]", words[at])[-1] if at < len(words) else ""
        if (name.lower() if _windows() else name) in ("cd", "chdir", "pushd", "popd"):
            self.change(name.lower(), words[at + 1 :], keyword, after)
            return True
        if name == "eval" or _given_code(words[at:]):
            self.why.add("inline")
        here = self.folders
        if moved or name == "chroot":
            self.why.add("folder")
            self.folders = []  # a relative name is not of this folder
        for i, word in enumerate(words):
            self.word(word, runs=i <= at)
            if "=" in word:  # --script=qc.py
                self.word(word.split("=", 1)[1], runs=False)
        self.folders = here
        return False

    def change(self, name: str, words: list[str], keyword: bool, after: str) -> None:
        to = [w for w in words if not (w == "--" or re.fullmatch(r"-[LPqsn]+", w) or (_windows() and w.lower() == "/d"))]
        if len(to) > 1:  # cd sub 2>/dev/null: the 2 is the redirect's
            to = [w for w in to if not w.isdigit()]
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
