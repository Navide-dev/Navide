"""The files a command line names, as far as the line itself tells.

Approving a pipeline command (``pipeline_command``) binds what these files
hold, so an edited script asks again. A line is split as a shell would at its
operators and followed through its ``cd``s; what cannot be followed is never
passed over in silence: ``script_lock`` says why, and the window shows it next
to the files before the user approves.

Only files the line names: what a script imports or sources, what a folder
given as an argument holds, and a program found through PATH are not looked at.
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
#: the line (-c, -e, -m); a file is too large or cannot be read; the line
#: cannot be split; a ``cd`` leads to a folder that cannot be told.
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
#: An operator in quotes: shlex gives it back looking like a real one.
_QUOTED_OPERATOR_RE = re.compile(r"\\[();<>|&]|(['\"])[();<>|&]+\1")

#: Words in front of a command that leave it the command.
_KEYWORDS = frozenset(("if", "then", "elif", "else", "while", "until", "do", "{", "!"))
_WRAPPERS = frozenset(("env", "exec", "nohup", "time", "command", "builtin", "nice", "sudo", "call"))
_ASSIGNMENT_RE = re.compile(r"[A-Za-z_]\w*\+?=")

_INLINE_RE = re.compile(r"-[A-Za-z]{0,2}[cem]|--(?:eval|exec|command|module|print)(?:=.*)?", re.S)
#: An interpreter also takes the code joined to the option (python3 -cprint).
_INTERPRETER_RE = re.compile(r"(?:python|pypy|perl|ruby|node|nodejs|deno|bun|php|lua|osascript|powershell|pwsh)[\d.]*(?:\.exe)?", re.I)
_INTERPRETER_INLINE_RE = re.compile(r"-[A-Za-z]{0,2}[cemEpr]")
_SHELL_RE = re.compile(r"[a-z]*sh(?:\.exe)?", re.I)
_SHELL_INLINE_RE = re.compile(r"-[A-Za-z]{0,2}c")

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


def _split(command: str) -> list[str]:
    """The words and runs of operators of the line. Raises ValueError."""
    windows = _windows()
    lexer = shlex.shlex(command, posix=not windows, punctuation_chars=_OPERATORS)
    lexer.whitespace_split = True
    lexer.commenters = ""
    if windows:
        lexer.quotes = '"'
    words = list(lexer)
    if windows:
        words = [w[1:-1] if len(w) > 1 and w[0] == w[-1] == '"' else w for w in words]
    return words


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
        keep_targets = _QUOTED_OPERATOR_RE.search(command) is not None
        words: list[str] = []
        target = False
        for token in _split(command):
            if not token or token.strip(_OPERATORS):
                if not target:
                    words.append(token)
                target = False
                continue
            for op in _OPERATOR_RE.findall(token):
                target = op in _WRITES and not keep_targets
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
        at, keyword = 0, False
        wrapped = False
        while at < len(words):
            word = words[at]
            if word in _KEYWORDS:
                keyword = True
            elif word in _WRAPPERS:
                wrapped = True
            elif not (_ASSIGNMENT_RE.match(word) or (wrapped and word.startswith("-"))):
                break
            at += 1
        name = re.split(r"[/\\]", words[at])[-1] if at < len(words) else ""
        if (name.lower() if _windows() else name) in ("cd", "chdir", "pushd", "popd"):
            self.change(name.lower(), words[at + 1 :], keyword, after)
            return True
        self.inline(name, words[at + 1 :])
        for i, word in enumerate(words):
            self.word(word, runs=i == at)
            if "=" in word:  # --script=qc.py
                self.word(word.split("=", 1)[1], runs=False)
        return False

    def inline(self, name: str, words: list[str]) -> None:
        own = _SHELL_INLINE_RE if _SHELL_RE.fullmatch(name) else _INTERPRETER_INLINE_RE if _INTERPRETER_RE.fullmatch(name) else None
        if name == "eval" or any(_INLINE_RE.fullmatch(w) or (own is not None and own.match(w)) for w in words):
            self.why.add("inline")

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
