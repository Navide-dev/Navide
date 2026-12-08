# realcli_scan.py: pure helpers for the real-CLI round (realcli.py). No app, no network, no key printed.
# A "needle" is the key itself, read from stdin by the caller. Results only ever carry paths, counts and booleans.
import os, pathlib, re, sys

# Places the key may legitimately live while an account exists; everything else on the disk must not hold it.
#   ~/.navide/cli-profiles/__secrets__*  Linux owner-only file, Windows DPAPI file (credential_vault.py)
#   ~/.navide/cli-profiles/codex/        Codex keeps the key in the slot's auth.json (api_key_accounts.py)
#   ~/.navide-panes/api-key/             per-pane copy, removed when the pane closes
# macOS keeps the Claude key in the login keychain, which is not a plain file and never matches a byte search.
SECURE_PARTS = ("/.navide/cli-profiles/__secrets__", "/.navide/cli-profiles/codex/", "/.navide-panes/api-key/")

SKIP_DIRS = {"node_modules", ".git", "__pycache__", "Cache", "Code Cache", "GPUCache", "DawnCache", "DawnGraphiteCache",
             "DawnWebGPUCache", "ShaderCache", "GrShaderCache", "GraphiteDawnCache", "Service Worker"}
MAX_FILE = 64 * 1024 * 1024


def norm(p):
    return str(p).replace("\\", "/")


def is_secure(path):
    s = norm(path)
    return any(part in s for part in SECURE_PARTS)


def variants(key):
    """The byte forms a key can take in a file: as typed, UTF-16 (Windows logs, registry exports), JSON-escaped."""
    out = {key.encode("utf-8"), key.encode("utf-16-le")}
    esc = key.replace("\\", "\\\\").replace("/", "\\/")
    out.add(esc.encode("utf-8"))
    return [v for v in out if v]


def file_has(path, needles):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE: return False
        with path.open("rb") as f: data = f.read()
    except (OSError, PermissionError):
        return False
    return any(n in data for n in needles)


def scan_tree(roots, key, include_secure=False):
    """Every file under roots that holds the key, split into (leaks, secure). Paths only."""
    needles = variants(key); leaks, secure = [], []
    for root in roots:
        root = pathlib.Path(root)
        if not root.exists(): continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                p = pathlib.Path(dirpath) / fn
                if not file_has(p, needles): continue
                (secure if is_secure(p) else leaks).append(norm(p))
    return sorted(leaks), sorted(secure)


def argv_hits(cmdlines, key):
    """Command lines (one string per process) that carry the key: never allowed, not even for a moment."""
    return [i for i, c in enumerate(cmdlines) if key in (c or "")]


def env_hits(environs, key):
    """Process environments that carry the key. For Claude the key must never be in a pane's environment
    (it comes from apiKeyHelper); for env-delivered CLIs it is expected in that one pane only."""
    return [i for i, e in enumerate(environs) if key in (e or "")]


def make_canary(agent):
    """A fake key that passes the app's checks for that CLI and is easy to search for. Built at run time only."""
    import secrets
    body = "navidecanary" + secrets.token_hex(16)
    prefix = {"claude": "sk-" + "ant-" + "api03-", "codex": "sk-" + "proj-"}.get(agent, "sk-")
    return prefix + body


def redact(text, key):
    """Anything echoed back from the app goes through here first."""
    if not key: return text
    return text.replace(key, "<key>")


def read_key_from_stdin():
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    key = raw.strip().lstrip("﻿")
    if not key or any(ch.isspace() for ch in key):
        raise SystemExit("realcli: expected one key on stdin, nothing else")
    return key


def secret_store_gone(home, profile_id, platform):
    """After delete: the account's own secret store item must be gone (files only; macOS keychain is checked by realcli.py)."""
    base = pathlib.Path(home) / ".navide" / "cli-profiles"
    hits = [norm(p) for d in base.glob("__secrets__*") for p in d.glob(f"cli-api-key-{profile_id}*")] if base.exists() else []
    return not hits, hits


ID_RE = re.compile(r"^[0-9a-f]{8}$")


# --- Reading a pane that runs the real CLI on a fake key -------------------------------------------------------------
# The fake key reaches the real endpoint and is refused there. These words in the pane log are that refusal
# (Claude Code prints the API's error), as opposed to the CLI never sending the key at all.
REFUSED = ("invalid x-api-key", "Invalid API key", "authentication_error", "401")
# The CLI asked for a sign-in or for a key of its own instead of using the account's key.
LOGIN_SCREEN = ("Select login method", "Choose the login method", "/login to sign in", "Not logged in")
# Claude Code found a key in its environment / settings and asks whether to use it: a key account must never show this.
ENV_KEY_PROMPT = ("Do you want to use this API key", "Detected a custom API key")


def seen(text, words):
    return [w for w in words if w in (text or "")]


def reach_verdict(log_text):
    """reach: PASS when the key was sent and refused (401), FAIL when the CLI asked for a sign-in or offered another key."""
    login, prompt, refused = seen(log_text, LOGIN_SCREEN), seen(log_text, ENV_KEY_PROMPT), seen(log_text, REFUSED)
    if login or prompt: return "FAIL", {"login_screen": login, "env_key_prompt": prompt, "refused": refused}
    if refused: return "PASS", {"refused": refused}
    return "FAIL", {"refused": [], "note": "no 401 and no reply in the pane log"}


def digest(v):
    import hashlib
    return hashlib.sha256(v.encode("utf-8")).hexdigest()


def precedence_verdict(case, rows, key_hash, decoy_hash, env_prompt):
    """precedence: which credential reached the stand-in API.
    case "key" / "token": the user's settings.json env holds another key (x-api-key / Bearer) and points
    ANTHROPIC_BASE_URL at the stand-in. The account's key must win: the env key reaching the API is a bug.
    case "url": only ANTHROPIC_BASE_URL. The account's key going to that URL is the user's own proxy at work (INFO)."""
    hashes = {h for r in rows for h in (r.get("x_api_key"), r.get("bearer")) if h}
    if case in ("key", "token"):
        if decoy_hash in hashes: return "FAIL", "env-wins"
        if env_prompt: return "FAIL", "env-key-prompt"
        if key_hash in hashes: return "PASS", "helper-wins"
        return "INFO", "no-request" if not rows else "unknown-credential"
    if key_hash in hashes: return "INFO", "base-url-followed"
    return "INFO", "no-request" if not rows else "unknown-credential"
