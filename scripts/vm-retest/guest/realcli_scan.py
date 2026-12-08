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
