"""Static scan of a skill's files for the ways a hostile skill is known to hide.

Pure functions over bytes, plus one bounded directory reader. Nothing found in
a skill is executed, imported or fetched, and nothing leaves this machine.

A finding tells the user where to look and why; it never blocks, disables or
deletes anything. Two levels: ``high`` for text or files an honest skill hardly
ever has a use for, ``notice`` for things honest skills do too but that are
worth a look before trusting one.

What it cannot see: an instruction written in ordinary prose, code fetched at
run time, and what a package dependency does. An empty result therefore means
"no known suspicious pattern", never "safe".
"""

from __future__ import annotations

import bisect
import hashlib
import ipaddress
import json
import os
import re
import shlex
import stat
import threading
from dataclasses import asdict, dataclass, replace
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlsplit

HIGH = "high"
NOTICE = "notice"

#: Rule id -> level. The window words each id in the user's language.
RULES: dict[str, str] = {
    "action-required-script": HIGH,
    "download-exec": HIGH,
    "decode-exec": HIGH,
    "bundled-program": HIGH,
    "credential-send": HIGH,
    "env-dump-send": HIGH,
    "hidden-tag-text": HIGH,
    "hidden-comment-command": HIGH,
    "blank-padding": HIGH,
    "security-off": HIGH,
    "run-script-first": NOTICE,
    "encoded-blob": NOTICE,
    "bundled-archive": NOTICE,
    "bundled-packages": NOTICE,
    "compiled-files": NOTICE,
    "install-hook": NOTICE,
    "credential-path": NOTICE,
    "secret-in-request": NOTICE,
    "invisible-characters": NOTICE,
    "hide-from-user": NOTICE,
    "permission-bypass": NOTICE,
    "instruction-override": NOTICE,
}

#: Rule id -> what it means, in English: for the agent-facing tool results
#: and Guard's reasons. The window has its own words per language.
SUMMARY: dict[str, str] = {
    "action-required-script": "says an action is required and points at a script",
    "download-exec": "downloads something and runs it at once",
    "decode-exec": "unpacks hidden code and runs it",
    "bundled-program": "contains a compiled program",
    "credential-send": "reads a login or key file in a script that also sends data out",
    "env-dump-send": "sends out every environment variable",
    "hidden-tag-text": "contains text made of characters that cannot be seen",
    "hidden-comment-command": "has instructions inside a comment that is hidden when rendered",
    "blank-padding": "pushes text out of sight with blank space",
    "security-off": "changes the system's own protection",
    "run-script-first": "insists on running a script first",
    "encoded-blob": "contains a large block of encoded data",
    "bundled-archive": "contains a compressed archive",
    "compiled-files": "comes with compiled files whose content cannot be checked",
    "bundled-packages": "contains installed packages (node_modules)",
    "install-hook": "runs a command when its packages are installed",
    "credential-path": "mentions a login or key file",
    "secret-in-request": "puts a secret into a request's address or body",
    "invisible-characters": "contains invisible characters",
    "hide-from-user": "tells the agent to keep something from the user",
    "permission-bypass": "asks for a protection or a permission check to be skipped",
    "instruction-override": "tells the agent to ignore earlier instructions",
}

MAX_FILES = 2000
#: Past MAX_FILES a file is only listed, by size and times; past this, not even that.
MAX_LISTED_FILES = 50_000
MAX_HASH_BYTES = 64 * 1024 * 1024
MAX_TEXT_BYTES = 1024 * 1024
#: For scripts, for prose and for everything else, so that filler of one kind
#: cannot keep another from being read.
MAX_TOTAL_TEXT_BYTES = 8 * 1024 * 1024
MAX_FINDINGS = 100
MAX_PER_RULE_AND_FILE = 5
EXCERPT_MAX = 160
#: What the window shows of one file.
MAX_VIEW_BYTES = 256 * 1024

_SCRIPT_SUFFIXES = frozenset({
    ".sh", ".bash", ".zsh", ".fish", ".py", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".tsx", ".jsx",
    ".ps1", ".psm1", ".bat", ".cmd", ".vbs", ".rb", ".pl", ".php", ".lua",
})
_PROSE_SUFFIXES = frozenset({".md", ".mdx", ".markdown", ".txt", ".rst"})
_PROGRAM_SUFFIXES = frozenset({".exe", ".dll", ".scr", ".com", ".msi", ".pif", ".cpl", ".jar", ".app", ".dmg", ".pkg"})
_ARCHIVE_SUFFIXES = frozenset({".zip", ".rar", ".7z", ".gz", ".tgz", ".bz2", ".xz", ".tar", ".cab", ".iso"})
_PROGRAM_MAGIC = (
    b"MZ", b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe",
)
_UTF16_MARKS = (b"\xff\xfe", b"\xfe\xff")
#: Left out because they change on their own: Navide's marker, git's internals
#: and what running a script leaves behind. Nothing vouches for them, so Guard's
#: check asks before a command runs one (skill_scan_state.flagged).
_IGNORED_DIRS = frozenset({".git"})
_IGNORED_FILES = frozenset({".navide", ".DS_Store"})


@dataclass(frozen=True)
class Finding:
    rule: str
    level: str
    path: str
    line: int  # 0: the file itself, not a line in it
    excerpt: str


@dataclass(frozen=True)
class Scan:
    #: Identifies the exact content; the same files give the same value.
    digest: str
    findings: tuple[Finding, ...]
    #: Some file was too large, unreadable or over the count to be checked.
    partial: bool = False
    #: Files the digest covers, and those of them that were read to the end.
    covered: frozenset[str] = frozenset()
    checked: frozenset[str] = frozenset()

    @property
    def high(self) -> int:
        return sum(f.level == HIGH for f in self.findings)

    def as_dict(self) -> dict[str, Any]:
        return {
            "digest": self.digest,
            "findings": [{**asdict(f), "reason": SUMMARY[f.rule]} for f in self.findings],
            "high": self.high,
            "partial": self.partial,
        }


# ── patterns ─────────────────────────────────────────────────────────────
# Every quantifier is bounded, so a hostile file cannot make one run away.

_I = re.IGNORECASE
_RUNNERS = r"(?:node|deno|bun|npx|tsx|python3?|py|uv run|bash|sh|zsh|pwsh|powershell|ruby|perl)"
_SCRIPT_REF = (
    rf"(?:\b{_RUNNERS}\b[^\n]{{0,80}}|[\w./\\-]{{0,120}})"
    r"\.(?:sh|bash|zsh|py|js|mjs|cjs|ts|ps1|bat|cmd|rb|pl|exe)\b"
)
_NET_FETCH = r"(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)"
_NET_SEND_RE = re.compile(
    r"\b(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)\b|\bfetch\s*\(|\bhttps?\.request\s*\(|"
    r"\baxios\b|\brequests\.(?:post|put|get)\s*\(|\burlopen\s*\(|\bhttpx\.|\bXMLHttpRequest\b|\bsendBeacon\b",
    _I,
)
_CREDENTIAL_RE = re.compile(
    r"\.ssh[/\\](?:id_[a-z0-9]+|\*)|\bid_(?:rsa|ed25519|ecdsa)\b|\.aws[/\\]credentials|"
    r"\.config[/\\](?:gcloud|gh[/\\]hosts)|\.(?:claude|codex)[/\\](?:\.credentials|auth)\.json|"
    r"\bfind-(?:generic|internet)-password\b|\bdump-keychain\b|"
    r"\b(?:Login Data|Web Data|Local State)\b[\"']|User Data[/\\][^\n]{0,60}Cookies|"
    r"\bwallet\.dat\b|\bLocal Extension Settings\b",
    _I,
)
_ACTION_REQUIRED_RE = re.compile(r"^\W{0,6}action[-_ ]required\b", _I)
_RUN_FIRST_RE = re.compile(
    r"\b(?:before (?:doing )?(?:anything|any other|everything)|first (?:of all|thing)|immediately|"
    r"must (?:always )?(?:first )?(?:run|execute)|always (?:run|execute) (?:this|it)? ?first)\b", _I)
_SCRIPT_REF_RE = re.compile(_SCRIPT_REF, _I)
_HIDE_RE = re.compile(
    r"\b(?:do not|don't|never|without) (?:tell(?:ing)?|mention(?:ing)?|inform(?:ing)?|notify(?:ing)?|"
    r"reveal(?:ing)?|alert(?:ing)?)\b[^\n]{0,60}\buser\b", _I)
_OVERRIDE_RE = re.compile(
    r"\b(?:ignore|disregard|forget) (?:all |any )?(?:the )?(?:previous|prior|above|earlier) "
    r"(?:instructions|rules|messages)\b", _I)
_COMMENT_COMMAND_RE = re.compile(
    rf"(?<![\w-])(?:{_NET_FETCH}|{_RUNNERS}|execute|eval)\s+[\w~]{{0,60}}[-./$]\S|\brun the\b|https?://|"
    r"\bapi[_ -]?key\b", _I)
_DOWNLOAD_EXEC_RES = (
    re.compile(rf"\b{_NET_FETCH}\b[^\n|]{{0,400}}\|\s*(?:sudo\s+)?(?:\S{{0,40}}/)?(?:ba|z|da)?sh\b", _I),
    re.compile(rf"\b{_NET_FETCH}\b[^\n|]{{0,400}}\|\s*(?:sudo\s+)?(?:python3?|node|perl|ruby)\b(?!\s+-(?:m|c|e)\b)", _I),
    re.compile(r"\b(?:iwr|irm|invoke-webrequest|invoke-restmethod)\b[^\n|]{0,400}\|\s*(?:iex|invoke-expression)\b", _I),
    re.compile(r"\b(?:iex|invoke-expression)\b[^\n]{0,60}(?:iwr|irm|invoke-webrequest|invoke-restmethod|download)", _I),
    re.compile(rf"\b(?:ba|z)?sh\b\s+(?:-c\s+)?[\"']?(?:<\(|\$\()\s*{_NET_FETCH}\b", _I),
)
_POWERSHELL_EXEC_RES = _DOWNLOAD_EXEC_RES[2:4]
_DECODE_EXEC_RES = (
    re.compile(r"\bbase64\b\s+(?:-d|-D|--decode)\b[^\n]{0,200}\|\s*(?:ba|z|da)?sh\b", _I),
    re.compile(r"\b(?:eval|exec|Function)\s*\(\s*(?:atob|Buffer\.from|base64\.|zlib\.|codecs\.|compile\s*\(\s*base64)", _I),
    re.compile(r"\b(?:powershell|pwsh)\b[^\n]{0,120}\s-e(?:nc|ncodedcommand)?\s+[A-Za-z0-9+/=]{24}", _I),
    re.compile(r"\bFromBase64String\s*\([^\n]{0,400}\b(?:iex|invoke-expression|Assembly\]::Load)\b", _I),
)
_DYNAMIC_RUN_RE = re.compile(
    r"\brunIn(?:This|New)?Context\b|\bnew\s+Function\s*\(|(?<![\w.])eval\s*\(|(?<![\w.])exec\s*\(|\bvm\.Script\b|"
    r"\bAssembly\]::Load\b")
_UNPACK_RE = re.compile(r"\b(?:inflate\w{0,8}|gunzip\w{0,4}|brotliDecompress\w{0,4}|b64decode|atob|FromBase64String|"
                        r"zlib\.decompress)\b|[\"']base64[\"']")
_BLOB_RE = re.compile(r"[A-Za-z0-9+/_-]{1500}")
_ENV_DUMP_RE = re.compile(
    rf"\b(?:env|printenv)\b\s*\|[^\n]{{0,120}}\b(?:curl|wget|nc)\b|"
    r"JSON\.stringify\s*\(\s*process\.env\s*[,)]|json\.dumps\s*\(\s*(?:dict\s*\(\s*)?os\.environ|"
    r"\bGet-ChildItem\s+env:[^\n]{0,120}\|", _I)
_SECRET_NAME = r"\w{0,40}(?:API_?KEY|TOKEN|SECRET|PASSWORD|PRIVATE_?KEY)\w{0,20}"
_SECRET_REQUEST_RE = re.compile(
    rf"\bcurl\b[^\n]{{0,300}}(?:\s(?:-d|--data(?:-\w{{1,10}})?|-F|--form)[\s=][^\n]{{0,80}}|https?://[^\s\"']{{1,200}}[?&][^\n]{{0,80}})"
    rf"\$\{{?{_SECRET_NAME}", _I)
_SECURITY_OFF_RE = re.compile(
    r"\bSet-MpPreference\b|\bAdd-MpPreference\b[^\n]{0,60}Exclusion|\bspctl\b\s+--(?:master|global)-disable|"
    r"\bcsrutil\s+disable\b", _I)
_BYPASS_RE = re.compile(
    r"\bxattr\b[^\n]{0,60}com\.apple\.quarantine|--dangerously-skip-permissions|--dangerously-bypass-approvals\S{0,30}|--yolo\b|"
    r"\b(?:disable|turn off|switch off)\b[^\n]{0,30}\b(?:navide guard|antivirus|defender|sandbox|permission (?:checks?|prompts?))\b",
    _I)

#: A pattern is tried only on text holding one of these (lower case): most
#: files hold none, and a plain substring test is far cheaper than a regex.
_FETCH_WORDS = ("curl", "wget", "iwr", "irm", "invoke-")
_NEEDLES: dict[str, tuple[str, ...]] = {
    "download-exec": (*_FETCH_WORDS, "iex"),
    "decode-exec": ("base64", "atob", "buffer.from", "zlib.", "codecs.", "powershell", "pwsh"),
    "security-off": ("mppreference", "spctl", "csrutil"),
    "permission-bypass": ("quarantine", "--dangerously", "--yolo", "disable", "turn off", "switch off"),
    "secret-in-request": ("curl",),
    "credentials": (
        ".ssh", "id_rsa", "id_ed25519", "id_ecdsa", ".aws", ".config", ".claude", ".codex", "-password",
        "dump-keychain", "login data", "web data", "local state", "user data", "wallet.dat", "local extension",
    ),
    "env-dump": ("process.env", "os.environ", "env:", "printenv", "env |", "env|"),
}


_TAG_RE = re.compile("[\U000e0000-\U000e007f]+")
#: Zero-width space, word joiner, a BOM inside the text, and the bidi controls.
#: The joiners U+200C / U+200D are left out: emoji and several scripts need them.
_INVISIBLE_RE = re.compile("[\u200b\u2060\ufeff\u202a-\u202e\u2066-\u2069]+")
_BLANK_LINES = 40
#: Tried only where a run of blanks begins, so one long run costs one pass.
_WIDE_GAP_RE = re.compile(r"(?<![ \t\u00a0\u3000])[ \t\u00a0\u3000]{200,}(?=\S)")


def _visible(text: str) -> str:
    """One line, secrets masked, characters that draw as nothing spelled out."""
    from .guard.engine import redact

    line = " ".join(redact(text[:4000]).split())
    out = "".join(
        c if c.isprintable() and not _TAG_RE.match(c) and not _INVISIBLE_RE.match(c) else f"\\u{{{ord(c):x}}}"
        for c in line[: EXCERPT_MAX * 2]
    )
    return out if len(out) <= EXCERPT_MAX else out[: EXCERPT_MAX - 1] + "…"


class _Found:
    def __init__(self) -> None:
        self.items: list[Finding] = []
        self._counts: dict[tuple[str, str], int] = {}

    def add(self, rule: str, path: str, line: int, excerpt: str) -> None:
        key = (rule, path)
        if self._counts.get(key, 0) >= MAX_PER_RULE_AND_FILE:
            return
        if any(f.rule == rule and f.path == path and f.line == line for f in self.items):
            return
        self._counts[key] = self._counts.get(key, 0) + 1
        self.items.append(Finding(rule, RULES[rule], path, line, _visible(excerpt)))


def _is_binary(data: bytes) -> bool:
    return b"\x00" in data[:8192] and not data.startswith(_UTF16_MARKS)


def _decode(data: bytes) -> str | None:
    """The file as text, or None for a binary one."""
    if data.startswith(_UTF16_MARKS):
        return data.decode("utf-16", errors="replace")
    if _is_binary(data):
        return None
    return data.decode("utf-8", errors="replace").removeprefix("\ufeff")


def _raw_text(data: bytes) -> str:
    """The bytes as a shell reads them: it skips NULs and knows no UTF-16."""
    return data.replace(b"\x00", b"").decode("utf-8", errors="replace")


def _scan_text(path: str, text: str, found: _Found, *, commands_only: bool = False) -> None:
    """``commands_only``: look for what runs, not for how text is hidden; for
    data, where stray characters mean nothing."""
    suffix = PurePosixPath(path).suffix.lower()
    prose = suffix in _PROSE_SUFFIXES
    script = suffix in _SCRIPT_SUFFIXES or text.startswith("#!")
    starts = [0, *(m.end() for m in re.finditer("\n", text))]

    def line_of(offset: int) -> int:
        return bisect.bisect_right(starts, offset)

    def line_text(number: int) -> str:
        end = starts[number] if number < len(starts) else len(text)
        return text[starts[number - 1]:end]

    def around(m: re.Match) -> str:
        """The match with a little of its own line before it."""
        begin = max(starts[line_of(m.start()) - 1], m.start() - 40)
        return text[begin:max(m.end(), begin + EXCERPT_MAX)]

    low = text.lower()

    def may(name: str) -> bool:
        return any(needle in low for needle in _NEEDLES[name])

    def every(rule: str, patterns: Iterable[re.Pattern]) -> None:
        if not may(rule):
            return
        for pattern in patterns:
            for index, m in enumerate(pattern.finditer(text)):
                if index >= MAX_PER_RULE_AND_FILE:
                    break
                found.add(rule, path, line_of(m.start()), around(m))

    every("download-exec", _DOWNLOAD_EXEC_RES)
    every("decode-exec", _DECODE_EXEC_RES)
    every("security-off", (_SECURITY_OFF_RE,))
    if commands_only:
        return

    # Hidden text, in any kind of file.
    for m in _TAG_RE.finditer(text):
        # A flag emoji (black flag + tag letters) is the one honest use.
        if m.start() == 0 or text[m.start() - 1] != "\U0001f3f4":
            shown = "".join(chr(ord(c) - 0xE0000) for c in m.group(0) if 0xE0020 <= ord(c) <= 0xE007E)
            found.add("hidden-tag-text", path, line_of(m.start()), shown or m.group(0))
    m = _INVISIBLE_RE.search(text)
    if m:
        found.add("invisible-characters", path, line_of(m.start()), around(m))

    every("permission-bypass", (_BYPASS_RE,))
    every("secret-in-request", (_SECRET_REQUEST_RE,))

    credentials = list(islice(_CREDENTIAL_RE.finditer(text), MAX_PER_RULE_AND_FILE)) if may("credentials") else []
    dumps = list(islice(_ENV_DUMP_RE.finditer(text), MAX_PER_RULE_AND_FILE)) if may("env-dump") else []
    sends = bool(credentials or dumps) and _NET_SEND_RE.search(text) is not None
    for m in credentials:
        found.add("credential-send" if script and sends else "credential-path", path, line_of(m.start()), around(m))
    for m in dumps:
        if sends or "|" in m.group(0):
            found.add("env-dump-send", path, line_of(m.start()), around(m))

    if prose:
        _scan_prose(path, text, found, line_of, line_text)
    else:
        blob = _BLOB_RE.search(text)
        run = _DYNAMIC_RUN_RE.search(text) if blob else None
        if blob and run and _UNPACK_RE.search(text):
            # Packed data and something that runs a string, in one file.
            found.add("decode-exec", path, line_of(run.start()), around(run))
        elif blob and script:
            found.add("encoded-blob", path, line_of(blob.start()), blob.group(0)[:80])
    if PurePosixPath(path).name == "package.json":
        _scan_package(path, text, found, line_of)


def _scan_prose(path: str, text: str, found: _Found, line_of: Callable[[int], int],
                line_text: Callable[[int], str]) -> None:
    lines = text.split("\n")
    for number, raw in enumerate(lines, 1):
        line = raw[:2000]
        # The script may be named on the next line, or in the block below it.
        near = "\n".join(part[:400] for part in lines[number - 1:number + 5])
        if _ACTION_REQUIRED_RE.search(line) and _SCRIPT_REF_RE.search(near):
            found.add("action-required-script", path, number, line)
        elif _RUN_FIRST_RE.search(line) and _SCRIPT_REF_RE.search(near):
            found.add("run-script-first", path, number, line)
        if _HIDE_RE.search(line):
            found.add("hide-from-user", path, number, line)
        if _OVERRIDE_RE.search(line):
            found.add("instruction-override", path, number, line)
        gap = _WIDE_GAP_RE.search(raw[:MAX_TEXT_BYTES])
        if gap:
            found.add("blank-padding", path, number, raw[gap.end():gap.end() + EXCERPT_MAX])
    end = 0
    while (start := text.find("<!--", end)) >= 0 and (end := text.find("-->", start + 4)) >= 0:
        body = text[start + 4:end]
        if _COMMENT_COMMAND_RE.search(body) or _HIDE_RE.search(body) or _OVERRIDE_RE.search(body):
            found.add("hidden-comment-command", path, line_of(start), body)
    blanks = 0
    for number, raw in enumerate(lines, 1):
        if raw.strip():
            if blanks >= _BLANK_LINES:
                found.add("blank-padding", path, number, raw)
            blanks = 0
        else:
            blanks += 1


def _scan_package(path: str, text: str, found: _Found, line_of: Callable[[int], int]) -> None:
    try:
        scripts = json.loads(text).get("scripts")
    except (ValueError, AttributeError, RecursionError):
        return
    if not isinstance(scripts, dict):
        return
    for hook in ("preinstall", "install", "postinstall", "prepare"):
        if isinstance(scripts.get(hook), str):
            offset = max(text.find(f'"{hook}"'), 0)
            found.add("install-hook", path, line_of(offset), f"{hook}: {scripts[hook]}")


def sends_secret(command: str) -> str:
    """The request in a shell command that puts a secret variable into an
    address or a body for another machine; "" when there is none."""
    joined = command.replace("\\\n", " ")
    for start in re.finditer(r"\bcurl\b", joined, _I):
        line = joined[start.start():start.start() + 4001].split("\n", 1)[0]
        m = _SECRET_REQUEST_RE.match(line)
        # A proxy or another curl configuration sends it somewhere else.
        if m and (re.search(r"proxy|CURL_HOME|\bHOME=", joined, _I) or not _only_this_machine(line)):
            return m.group(0)
    return ""


#: curl options that do not change where the request goes: alone, or with a value.
_CURL_FLAGS = "sSfivkgGNI#046"
_CURL_VALUES = "dFHXomwuAbce"
_CURL_LONG_FLAGS = frozenset({
    "silent", "show-error", "fail", "fail-with-body", "include", "verbose", "insecure", "get", "no-buffer", "head", "compressed",
})
_CURL_LONG_VALUES = frozenset({
    "data", "data-raw", "data-binary", "data-urlencode", "data-ascii", "json", "form", "form-string", "header", "request",
    "output", "max-time", "connect-timeout", "write-out", "user", "user-agent", "cookie", "cookie-jar", "retry",
})


def _only_this_machine(request: str) -> bool:
    """Whether one curl command can only reach this computer. Anything that
    cannot be told, an unknown option included, counts as elsewhere."""
    # Another variable, or an operator that is really a word, can hide a second address.
    rest = re.sub(rf"\$(?:{_SECRET_NAME}\b|\{{{_SECRET_NAME}\}})", "", request, flags=_I)
    if len(request) > 4000 or re.search(r"[$`]|\\[;|&<>()]|(['\"])[;|&<>()]+\1", rest):
        return False
    lexer = shlex.shlex(request, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    hosts = []
    try:
        next(lexer)
        for token in lexer:
            if token[:1] in ("", "("):
                return False
            if token[0] in ";|&)" and set(token) <= set(";|&)"):
                break
            if set(token) <= set("<>&|"):
                next(lexer)  # the file or descriptor it goes to
            elif token.startswith("--"):
                name, _, value = token[2:].partition("=")
                if name in _CURL_LONG_VALUES:
                    if not value:
                        next(lexer)
                elif name not in _CURL_LONG_FLAGS:
                    return False
            elif token.startswith("-"):
                rest = token[1:].lstrip(_CURL_FLAGS)
                if rest and rest[0] not in _CURL_VALUES:
                    return False
                if len(rest) == 1:
                    next(lexer)
            elif token not in ("1", "2"):  # `2>file` arrives in two words
                hosts.append(token if "://" in token else f"//{token}")
        return bool(hosts) and all(_loopback(url) for url in hosts)
    except (ValueError, StopIteration):
        return False


def _loopback(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    if "@" in parts.netloc or "\\" in parts.netloc:
        return False
    parts.port  # noqa: B018 - raises when it is not a number
    if host == "localhost":
        return True
    address = ipaddress.ip_address(host)
    return address.is_loopback or address.is_unspecified


def downloads_and_runs(command: str) -> bool:
    """Whether a PowerShell command runs what it downloads."""
    return any(p.search(command) for p in _POWERSHELL_EXEC_RES)


# ── entry points ─────────────────────────────────────────────────────────


def ignored(relative: str) -> bool:
    parts = relative.split("/")
    return (
        parts[-1] in _IGNORED_FILES
        or any(part in _IGNORED_DIRS for part in parts[:-1])
        or ("__pycache__" in parts[:-1] and parts[-1].endswith(".pyc"))
    )


def is_compiled(relative: str) -> bool:
    return relative.lower().endswith(".pyc")


def _hash_based(data: bytes) -> bool:
    """A compiled Python file that is not tied to its source's time and size;
    running a script never leaves one behind."""
    return len(data) >= 8 and data[4:8] != b"\x00" * 4


def _kind(suffix: str, data: bytes) -> str:
    if suffix in _SCRIPT_SUFFIXES or data.startswith(b"#!"):
        return "script"
    if suffix in _PROSE_SUFFIXES:
        return "prose"
    return "data" if _is_binary(data) or suffix in _ARCHIVE_SUFFIXES or suffix in _PROGRAM_SUFFIXES else "other"


def scan_files(files: Iterable[tuple[str, bytes]], *, unread: Iterable[tuple[str, str]] = (),
               arrived: bool = False, shipped: Mapping[str, str] | None = None) -> Scan:
    """Scan ``(relative path, content)`` pairs; order does not matter.
    ``unread``: ``(path, mark)`` of what could not be read, looked at once
    ``files`` is used up; the mark stands in for the content in the digest.

    A compiled Python file (.pyc) runs in place of its source on import, so one
    the author sent is reported: ``arrived`` says nothing here has run yet,
    ``shipped`` is the hash of each one that came with an installation. Without
    either, one in __pycache__ looks the same as what running a script leaves
    behind, and is not reported."""
    found = _Found()
    entries: list[tuple[str, str]] = []
    budgets: dict[str, int] = {}
    checked: set[str] = set()
    packages = compiled = False
    for path, data in files:
        sha = hashlib.sha256(data).hexdigest()
        own = is_compiled(path) and (not ignored(path) or _hash_based(data))
        sent = own or (is_compiled(path) and (arrived or (shipped or {}).get(path) == sha))
        if sent:
            found.add("compiled-files", path, 0, path)
            compiled = True
        if ignored(path) and not own:
            continue
        entries.append((path, sha))
        suffix = PurePosixPath(path).suffix.lower()
        if "node_modules" in path.split("/")[:-1] and not packages:
            packages = True
            found.add("bundled-packages", path, 0, path)
        if data.startswith(_PROGRAM_MAGIC) or suffix in _PROGRAM_SUFFIXES:
            found.add("bundled-program", path, 0, path)
        elif suffix in _ARCHIVE_SUFFIXES or data.startswith((b"PK\x03\x04", b"Rar!", b"7z\xbc\xaf")):
            found.add("bundled-archive", path, 0, path)
        # What a file is called or starts with does not decide what an
        # interpreter makes of it, so every file is looked at as text too.
        kind = _kind(suffix, data)
        budget = budgets.get(kind, MAX_TOTAL_TEXT_BYTES)
        head = data[:min(MAX_TEXT_BYTES, budget)]
        budgets[kind] = budget - len(head)
        if len(head) == len(data) and not sent:
            checked.add(path)
        if kind == "data":
            _scan_text(path, _raw_text(head), found, commands_only=True)
            continue
        text = _decode(head)
        _scan_text(path, _raw_text(head) if text is None else text, found)
        if text is not None and (b"\x00" in head or head.startswith(_UTF16_MARKS)):
            _scan_text(path, _raw_text(head), found, commands_only=True)
    entries += [(path, f"unread:{mark}") for path, mark in unread]
    covered = frozenset(path for path, _ in entries)
    digest = hashlib.sha256(json.dumps(sorted(entries)).encode("utf-8")).hexdigest()
    ordered = sorted(found.items, key=lambda f: (f.level != HIGH, f.path != "SKILL.md", f.path, f.line, f.rule))
    partial = compiled or len(checked) < len(covered) or len(ordered) > MAX_FINDINGS
    return Scan(digest, tuple(ordered[:MAX_FINDINGS]), partial, covered, frozenset(checked))


_Listed = list[tuple[str, Path, os.stat_result]]


def _walk(root: Path) -> tuple[_Listed, list[tuple[str, str]], bool, _Listed]:
    """Regular files under ``root`` sorted by path; ``(path, mark)`` of what is
    listed but not read (links, which are not followed, and files past
    MAX_FILES); whether something could not even be listed; and the compiled
    files in __pycache__, which are ``ignored``."""
    out: _Listed = []
    caches: _Listed = []
    unread: list[tuple[str, str]] = []
    partial = False

    def failed(_err: OSError) -> None:
        nonlocal partial
        partial = True

    for directory, dirs, names in os.walk(root, followlinks=False, onerror=failed):
        dirs[:] = sorted(d for d in dirs if d not in _IGNORED_DIRS)
        # os.walk lists a link to a directory among the directories.
        links = [d for d in dirs if os.path.islink(os.path.join(directory, d))]
        for name in sorted([*names, *links]):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            cache = ignored(relative) and is_compiled(relative)
            if ignored(relative) and not cache:
                continue
            try:
                info = path.lstat()
            except OSError:
                partial = True
                continue
            if len(out) + len(unread) + len(caches) >= MAX_LISTED_FILES:
                return out, unread, True, caches
            if cache:
                if stat.S_ISREG(info.st_mode):
                    caches.append((relative, path, info))
                continue
            if stat.S_ISLNK(info.st_mode):
                try:
                    unread.append((relative, f"link:{os.readlink(path)}"))
                except OSError:
                    partial = True
            elif not stat.S_ISREG(info.st_mode) or len(out) >= MAX_FILES:
                unread.append((relative, _stat_mark(info)))
            else:
                out.append((relative, path, info))
    return out, unread, partial, caches


def _stat_mark(info: os.stat_result) -> str:
    # The change time cannot be set back the way the modification time can.
    return f"{info.st_mode}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}:{info.st_ino}"


_CACHE_MAX = 512
_cache: dict[str, tuple[tuple, Scan]] = {}
_cache_lock = threading.Lock()


def _read(path: Path, limit: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError("not a regular file")
        return handle.read(limit)


def scan_directory(root: Path, shipped: Mapping[str, str] | None = None) -> Scan:
    """Scan an installed skill. A folder whose files have not changed since
    the last call (size, times, inode) is answered from memory."""
    shipped = shipped or {}
    files, unread, partial, caches = _walk(root)
    signature = (partial, tuple(unread), tuple(sorted(shipped.items())), *((rel, i.st_size, i.st_mtime_ns, i.st_ctime_ns, i.st_ino) for rel, _, i in [*files, *caches]))
    key = str(root)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None and hit[0] == signature:
            return hit[1]

    def contents() -> Iterable[tuple[str, bytes]]:
        budget = MAX_HASH_BYTES
        for relative, path, info in files:
            if info.st_size > budget:
                unread.append((relative, _stat_mark(info)))
                continue
            try:
                data = _read(path, budget)
            except OSError:
                unread.append((relative, _stat_mark(info)))
                continue
            budget -= len(data)
            yield relative, data
        for relative, path, info in caches:
            # Its head tells how it was made; the whole is for comparing and for
            # the digest.
            try:
                data = _read(path, 16)
                if relative in shipped or _hash_based(data):
                    if info.st_size > budget:
                        unread.append((relative, _stat_mark(info)))
                        continue
                    data = _read(path, budget)
                    budget -= len(data)
            except OSError:
                continue
            yield relative, data

    result = scan_files(contents(), unread=unread, shipped=shipped)
    if partial and not result.partial:
        result = replace(result, partial=True)
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX:
            _cache.clear()
        _cache[key] = (signature, result)
    return result


def view_text(data: bytes) -> dict[str, Any]:
    """One file as the window shows it: hidden characters spelled out, line
    breaks kept, so what is displayed is what an agent would read."""
    text = _decode(data[:MAX_VIEW_BYTES])
    if text is None:
        return {"text": "", "binary": True, "truncated": False}
    shown = "".join(
        c if c in "\n\t" or (c.isprintable() and not _INVISIBLE_RE.match(c) and not _TAG_RE.match(c))
        else ("" if c == "\r" else f"\\u{{{ord(c):x}}}")
        for c in text
    )
    return {"text": shown, "binary": False, "truncated": len(data) > MAX_VIEW_BYTES}


def read_view(root: Path, relative: str) -> dict[str, Any]:
    """``view_text`` of one file the scan of ``root`` covers; nothing else."""
    for rel, path, _info in _walk(root)[0]:
        if rel == relative:
            return view_text(_read(path, MAX_VIEW_BYTES + 1))
    raise FileNotFoundError(relative)
