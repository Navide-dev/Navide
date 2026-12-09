# realcli.py <root> <phase> [args]: real-CLI round. Panes run the real CLI with an API-key account, driven the way a user would.
# The key only ever arrives on stdin (host/realcli.sh pipes it in) and is never printed, logged, written or put in argv.
#   add <agent> <name>          key on stdin -> API-key account (cli_profiles.api_key_create) + allowAgents on. Prints the id.
#   gate <id> <ws>              allowAgents off -> cli_open_agent account=<id> must be refused; on again -> must open (then closed)
#   open <id> <ws> <pane>       cli_open_agent account=<id>; reports runs_on / fixed and the pane's status
#   reach <ws> <pane>           one prompt on the fake key: the real CLI must send it to the real endpoint and show the
#                               401 it gets back (realcli_scan.reach_verdict); a sign-in screen or a key prompt is a FAIL
#   precedence <id> <ws> <case> key on stdin. ~/.claude/settings.json env gets a second fake key (case key: ANTHROPIC_API_KEY,
#                               token: ANTHROPIC_AUTH_TOKEN) and ANTHROPIC_BASE_URL -> realcli_capture.py, or the URL alone
#                               (case url). A pane on account <id> sends one prompt; the stand-in notes which key came in
#                               (hashes only). The env key winning over the account's apiKeyHelper is a bug
#                               (realcli_scan.precedence_verdict). Needs unstub first; settings are put back after.
#   close <ws> <pane>           cli_close_agent
#   scan [after]                key on stdin -> search disk, process argv and environments; prints paths and counts only.
#                               "after" (account deleted): the secure store must not hold it either
#   delete <id>                 cli_profiles.api_key_delete, then check: profile gone, secret store gone, helper gone
#   unstub / restub             take the local fake model (guest-setup.py) out of ~/.claude/settings.json and put it back.
#                               A key account's settings.json is a copy of that file plus apiKeyHelper (api_key_accounts.py:850-853),
#                               so with the stub in place the real key would be sent to 127.0.0.1:8951 or lose to the stub key.
#   kiro-whoami                 kiro-cli whoami with the default home and with a fresh KIRO_HOME (login visible or not)
#   kiro-files                  names and sizes (never contents) of kiro-cli's files under the home folder
# The main-window gate: api_key_* calls are refused for a plain token holder (app.is_main_window). This script proves the
# connection the way the window does (ws.welcome challenge -> window.agentTeam.proveWindow over CDP -> window.prove ->
# ui.invoke.ready), so the account is created by the same handler the Settings page uses. Test VM only (needs the CDP port).
import json, os, pathlib, shutil, subprocess, sys, tempfile, time, urllib.request
ROOTP, PH = sys.argv[1], sys.argv[2]; ARGS = sys.argv[3:]; sys.argv = ["d", ROOTP, "x"]
sys.path.insert(0, ROOTP)
import realcli_scan as S
exec(open(ROOTP + "/drv.py", encoding="utf-8").read().split("PH = {")[0])
WIN = os.name == "nt"; MAC = sys.platform == "darwin"
HOME = pathlib.Path.home(); SF = pathlib.Path(ROOTP) / "realcli.json"
OUT = pathlib.Path(ROOTP) / "realcli.jsonl"
st = json.loads(SF.read_text(encoding="utf-8")) if SF.exists() else {}
def save(): SF.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
KEY = None  # set only by phases that read stdin; every printed string passes through S.redact


def res(item, status, detail):
    line = json.dumps({"item": item, "status": status, "detail": detail, "at": time.strftime("%H:%M:%S")}, ensure_ascii=False)
    line = S.redact(line, KEY)
    with OUT.open("a", encoding="utf-8") as f: f.write(line + "\n")
    sys.stdout.buffer.write((status + " " + item + " " + line[:2500] + "\n").encode("utf-8")); sys.stdout.flush()


class MainWs(B):
    """A backend connection that proves itself a main window, as useBackend.ts does on ws.welcome."""
    def __init__(self):
        super().__init__()
        nonce = None; end = time.time() + 20
        while time.time() < end and nonce is None:
            m = json.loads(self.ws.recv())
            if m.get("type") == "ws.welcome": nonce = (m.get("payload") or {}).get("windowChallenge")
        if not nonce: raise SystemExit("realcli: no ws.welcome challenge")
        win = app_windows()[0]
        proof = Cdp(win).ev(f"window.agentTeam.proveWindow({json.dumps(nonce)})")
        if not isinstance(proof, str) or not proof: raise SystemExit("realcli: the main window did not sign the challenge")
        r = self.call("window.prove", proof=proof)
        if not (r.get("payload") or {}).get("proved"): raise SystemExit("realcli: window.prove refused")
        self.call("ui.invoke.ready")  # no workspaces, no focus: the real window keeps getting UI actions first

    def ok(self, t, **p):
        m = self.call(t, **p)
        if m.get("ok") is False: return {"ok": False, "error": m.get("error")}
        return m.get("payload") or {}


def mcp(url, tool, args):
    sid = {}
    def rpc(method, params, notify=False):
        d = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify: d["id"] = 1 + secrets.randbelow(1 << 20)
        rq = urllib.request.Request(url, json.dumps(d).encode(), {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **sid})
        with urllib.request.urlopen(rq, timeout=300) as r:
            if r.headers.get("mcp-session-id"): sid["mcp-session-id"] = r.headers["mcp-session-id"]
            t = r.read().decode("utf-8", "replace")
        for l in t.splitlines():
            if l.startswith("data:"): return json.loads(l[5:])
        return json.loads(t) if t.strip() else {}
    rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "realcli", "version": "1"}})
    rpc("notifications/initialized", {}, notify=True)
    out = rpc("tools/call", {"name": tool, "arguments": args})
    try: return json.loads(out["result"]["content"][0]["text"])
    except Exception: return out


def ext(tool, args):
    b = B(); a = b.call("external_access.set", enabled=True)["payload"]
    try: return mcp(f"http://127.0.0.1:{a['port']}/plan-mcp?client=external&t={a['token']}", tool, args)
    finally: b.call("external_access.set", enabled=False)


def wsp(name): p = pathlib.Path(ROOTP) / name; p.mkdir(exist_ok=True); return str(p)
def target(ws, pane): return f"{pathlib.Path(ws).name}/{pane}"


def profiles():
    return (B().call("cli_profiles.list").get("payload") or {}).get("profiles") or []


def open_pane(pid, ws, pane, task=""):
    a = {"agent": st["accounts"][pid]["agentKey"], "name": pane, "workspace_path": ws, "account": pid}
    a["task"] = task or "Wait for instructions."  # cli_open_agent requires a task (0.2.55)
    return ext("cli_open_agent", a)


def cmdlines():
    if WIN:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return r.stdout.splitlines()
    r = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True, errors="replace")
    return r.stdout.splitlines()


def environs():
    """Environments of this user's processes (Linux /proc, macOS ps -E). Windows: not readable without a debugger; skipped."""
    if WIN: return None
    if MAC:
        r = subprocess.run(["ps", "-axwwE", "-o", "command="], capture_output=True, text=True, errors="replace")
        return r.stdout.splitlines()
    out = []
    for d in pathlib.Path("/proc").glob("[0-9]*"):
        try: out.append((d / "environ").read_bytes().decode("utf-8", "replace"))
        except OSError: pass
    return out


def scan_roots():
    roots = [HOME]
    if not WIN: roots += [pathlib.Path(tempfile.gettempdir()), pathlib.Path("/tmp"), pathlib.Path("/var/tmp")]
    else: roots += [pathlib.Path(os.environ.get("TEMP", str(HOME / "AppData/Local/Temp"))), pathlib.Path(os.environ.get("ProgramData", "C:/ProgramData"))]
    seen, out = set(), []
    for r in roots:
        k = str(r.resolve()) if r.exists() else str(r)
        if k not in seen: seen.add(k); out.append(r)
    return out


if PH == "add":
    agent, name = ARGS[0], ARGS[1]; KEY = S.read_key_from_stdin()
    w = MainWs(); r = w.ok("cli_profiles.api_key_create", agentKey=agent, name=name, secret=KEY)
    prof = r.get("profile") if r.get("ok", True) else None
    if not prof: res("add", "FAIL", {"agent": agent, "reply": r}); sys.exit(1)
    u = w.ok("cli_profiles.api_key_update", id=prof["id"], allowAgents=True)
    st.setdefault("accounts", {})[prof["id"]] = {"agentKey": agent, "name": name, "at": time.strftime("%H:%M:%S")}; save()
    keep = {k: prof.get(k) for k in ("id", "agentKey", "authKind", "name")}
    res("add", "PASS" if prof.get("authKind") == "api-key" and (u.get("profile") or {}).get("allowAgents") is True else "FAIL",
        keep | {"allowAgents": (u.get("profile") or {}).get("allowAgents")})
elif PH == "gate":
    pid, ws = ARGS[0], wsp(ARGS[1]); w = MainWs()
    w.ok("cli_profiles.api_key_update", id=pid, allowAgents=False)
    off = open_pane(pid, ws, "gate-off")
    w = MainWs(); w.ok("cli_profiles.api_key_update", id=pid, allowAgents=True)
    on = open_pane(pid, ws, "gate-on"); time.sleep(5)
    closed = ext("cli_close_agent", {"target": target(ws, "gate-on"), "workspace_path": ws}) if on.get("ok") else None
    res("gate", "PASS" if not off.get("ok") and on.get("ok") else "FAIL",
        {"off": {k: off.get(k) for k in ("ok", "error_code", "error")}, "on": {k: on.get(k) for k in ("ok", "account", "kickoff")}, "closed": bool(closed and closed.get("ok"))})
elif PH == "open":
    pid, ws, pane = ARGS[0], wsp(ARGS[1]), ARGS[2]
    r = open_pane(pid, ws, pane); time.sleep(10)
    s = ext("cli_get_status", {"target": target(ws, pane), "workspace_path": ws})
    acct = r.get("account") or {}
    st.setdefault("panes", {})[pane] = {"ws": ws, "profile": pid, "pane_id": r.get("pane_id")}; save()
    res("open", "PASS" if r.get("ok") and acct.get("runs_on") == "api-key" and acct.get("profile_id") == pid and s.get("ok") else "FAIL",
        {"open": {k: r.get(k) for k in ("ok", "pane_id", "kickoff", "error_code", "error")}, "account": acct,
         "status": {k: s.get(k) for k in ("ok", "agent_key", "status", "state", "busy", "realized")}})
elif PH == "reach":
    ws, pane = wsp(ARGS[0]), ARGS[1]
    r = ext("cli_send_and_wait", {"to": target(ws, pane), "text": "Reply with the word ok.", "timeout_s": 120})
    end = time.time() + 120; v = ("FAIL", {})
    while time.time() < end:
        lg = json.dumps(ext("cli_read_log", {"target": target(ws, pane), "workspace_path": ws, "lines": 120}), ensure_ascii=False)
        v = S.reach_verdict(lg)
        if v[0] == "PASS" or v[1].get("login_screen") or v[1].get("env_key_prompt"): break
        time.sleep(15)
    res("reach", v[0], {"send": {k: r.get(k) for k in ("ok", "idle", "source", "reason", "delivery_status")}} | v[1])
elif PH == "precedence":
    pid, ws, case = ARGS[0], wsp(ARGS[1]), ARGS[2]; KEY = S.read_key_from_stdin()
    if case not in ("key", "token", "url"): sys.exit("case is key, token or url")
    if not (pathlib.Path(ROOTP) / "claude-settings.stub.json").exists():
        res("precedence-" + case, "STOP", {"error": "run unstub first"}); sys.exit(1)
    decoy = S.make_canary("claude"); port = 8961; cap = pathlib.Path(ROOTP) / f"capture-{case}.jsonl"; cap.unlink(missing_ok=True)
    cs = HOME / ".claude" / "settings.json"; before = cs.read_text(encoding="utf-8") if cs.exists() else None
    d = json.loads(before) if before else {}; env = d.setdefault("env", {})
    env["ANTHROPIC_BASE_URL"] = f"http://127.0.0.1:{port}"
    if case == "key": env["ANTHROPIC_API_KEY"] = decoy
    if case == "token": env["ANTHROPIC_AUTH_TOKEN"] = decoy
    cs.write_text(json.dumps(d, indent=2), encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(pathlib.Path(ROOTP) / "realcli_capture.py"), str(port), str(cap)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    st["capture_pid"] = proc.pid; save(); pane = "pr-" + case; rows = []; lg = ""; o = {}
    try:
        o = open_pane(pid, ws, pane); time.sleep(15)
        ext("cli_send", {"to": target(ws, pane), "text": "Reply with the word ok."})
        end = time.time() + 120
        while time.time() < end:
            rows = [json.loads(l) for l in cap.read_text(encoding="utf-8").splitlines()] if cap.exists() else []
            lg = json.dumps(ext("cli_read_log", {"target": target(ws, pane), "workspace_path": ws, "lines": 120}), ensure_ascii=False)
            if rows or S.seen(lg, S.ENV_KEY_PROMPT): break
            time.sleep(10)
        time.sleep(5); rows = [json.loads(l) for l in cap.read_text(encoding="utf-8").splitlines()] if cap.exists() else rows
        ext("cli_close_agent", {"target": target(ws, pane), "workspace_path": ws})
    finally:
        proc.terminate(); proc.wait(timeout=10); st.pop("capture_pid", None); save()
        if before is None: cs.unlink(missing_ok=True)
        else: cs.write_text(before, encoding="utf-8")
    status, verdict = S.precedence_verdict(case, rows, S.digest(KEY), S.digest(decoy), bool(S.seen(lg, S.ENV_KEY_PROMPT)))
    res("precedence-" + case, status, {"verdict": verdict, "opened": {k: o.get(k) for k in ("ok", "error_code")} | {"account": o.get("account")},
        "requests": [{"path": r["path"], "key": "account" if S.digest(KEY) in (r.get("x_api_key"), r.get("bearer")) else
                      ("settings-env" if S.digest(decoy) in (r.get("x_api_key"), r.get("bearer")) else ("none" if not (r.get("x_api_key") or r.get("bearer")) else "other"))}
                     for r in rows][:20],
        "env_key_prompt": S.seen(lg, S.ENV_KEY_PROMPT), "login_screen": S.seen(lg, S.LOGIN_SCREEN)})
elif PH == "close":
    ws, pane = wsp(ARGS[0]), ARGS[1]
    r = ext("cli_close_agent", {"target": target(ws, pane), "workspace_path": ws}); time.sleep(5)
    pd = (st.get("panes") or {}).get(pane, {}).get("pane_id")
    left = [S.norm(p) for p in (HOME / ".navide-panes/api-key").glob(f"*/{pd}")] if pd else []
    res("close", "PASS" if r.get("ok") and not left else "FAIL", {"close": {k: r.get(k) for k in ("ok", "error_code")}, "pane_key_dirs_left": left})
elif PH == "scan":
    KEY = S.read_key_from_stdin(); t0 = time.time()
    leaks, secure = S.scan_tree(scan_roots(), KEY)
    cl = cmdlines(); argv = [S.redact(cl[i], KEY)[:160] for i in S.argv_hits(cl, KEY)]
    en = environs(); envh = None if en is None else len(S.env_hits(en, KEY))
    after = bool(ARGS) and ARGS[0] == "after"
    res("scan-after-delete" if after else "scan", "PASS" if not leaks and not argv and not (after and secure) else "FAIL",
        {"leaks": leaks, "secure_store_hits": secure, "argv_hits": argv, "env_hits": envh, "roots": [S.norm(r) for r in scan_roots()],
         "seconds": round(time.time() - t0)})
elif PH == "delete":
    pid = ARGS[0]; w = MainWs(); r = w.ok("cli_profiles.api_key_delete", id=pid)
    still = [p.get("id") for p in profiles() if p.get("id") == pid]
    gone, hits = S.secret_store_gone(HOME, pid, sys.platform)
    helpers = [S.norm(p) for p in (HOME / ".navide/cli-profiles").rglob("navide-api-key-helper*") if pid in S.norm(p)]
    kc = None
    if MAC:
        d = subprocess.run(["security", "dump-keychain"], capture_output=True, text=True, errors="replace").stdout  # attributes only, no -d
        kc = f"cli-api-key-{pid}" in d
    if r.get("ok", True) and not still: st.get("accounts", {}).pop(pid, None); save()
    res("delete", "PASS" if r.get("ok", True) and not still and gone and not helpers and not kc else "FAIL",
        {"reply": r if not r.get("ok", True) else {"ok": True}, "profile_left": bool(still), "secret_files_left": hits,
         "helpers_left": helpers, "keychain_item_left": kc})
elif PH in ("unstub", "restub"):
    cs = HOME / ".claude" / "settings.json"; bk = pathlib.Path(ROOTP) / "claude-settings.stub.json"
    STUB = ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
    if PH == "unstub":
        d = json.loads(cs.read_text(encoding="utf-8")) if cs.exists() else {}
        if not bk.exists(): bk.write_text(json.dumps(d, indent=2), encoding="utf-8")
        env = d.get("env") or {}; gone = [k for k in STUB if env.pop(k, None) is not None]
        cs.parent.mkdir(exist_ok=True); cs.write_text(json.dumps(d, indent=2), encoding="utf-8")
        res("unstub", "PASS", {"removed": gone, "left_env": sorted(env)})
    else:
        ok = bk.exists()
        if ok: cs.write_text(bk.read_text(encoding="utf-8"), encoding="utf-8"); bk.unlink()
        res("restub", "PASS" if ok else "FAIL", {"restored": ok})
elif PH == "kiro-whoami":
    exe = shutil.which("kiro-cli")
    if not exe: res("kiro-whoami", "STOP", {"error": "kiro-cli not on PATH"}); sys.exit(1)
    def who(env):
        r = subprocess.run([exe, "whoami"], capture_output=True, text=True, env=env, timeout=60, errors="replace")
        out = (r.stdout + r.stderr).strip()
        # Keep the verdict, drop the identity: an e-mail or account id is never written down.
        signed = r.returncode == 0 and not any(x in out.lower() for x in ("not logged in", "not signed in", "no active session", "please log in"))
        kind = "api-key" if "api key" in out.lower() or "ksk_" in out else ("builder-id" if "builder" in out.lower() else ("identity-center" if "identity center" in out.lower() else None))
        return {"rc": r.returncode, "signed_in": signed, "kind": kind, "words": len(out.split())}
    fresh = tempfile.mkdtemp(prefix="kiro-home-")
    try:
        base = who(dict(os.environ)); clean = who(dict(os.environ, KIRO_HOME=fresh))
    finally:
        shutil.rmtree(fresh, ignore_errors=True)
    v = "ISOLATED" if base["signed_in"] and not clean["signed_in"] else ("SHARED" if base["signed_in"] and clean["signed_in"] else "NO-LOGIN")
    ver = subprocess.run([exe, "--version"], capture_output=True, text=True, errors="replace").stdout.strip()[:60]
    res("kiro-whoami", "INFO", {"verdict": v, "default_home": base, "fresh_KIRO_HOME": clean, "version": ver})
elif PH == "kiro-files":
    cands = [HOME / ".kiro", HOME / ".aws", HOME / ".local/share/kiro-cli", HOME / ".config/kiro-cli",
             HOME / "Library/Application Support/kiro-cli", HOME / "AppData/Roaming/kiro-cli", HOME / "AppData/Local/kiro-cli"]
    rows = {}
    for c in cands:
        if c.exists():
            rows[S.norm(c)] = sorted(f"{S.norm(p.relative_to(c))} {p.stat().st_size}" for p in c.rglob("*") if p.is_file())[:80]
    res("kiro-files", "INFO", rows)
else:
    sys.exit("unknown phase " + PH)
