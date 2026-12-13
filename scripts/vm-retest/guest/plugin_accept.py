# plugin_accept.py <root> <phase> [arg]: the 0.2.53 third-party plugin acceptance run (tests/vm-plugins probes).
# Driven through the real app: backend WS, the external MCP bus and CDP on 127.0.0.1:9223, like the other guest scripts.
# Every verdict is one line of <root>/plugin-results.jsonl:
#   {"platform", "cap", "probe", "item", "status": PASS|FAIL|SKIP|PENDING|MANUAL, "reason", "detail", "at"}
# host/plugin-matrix.py turns one file per platform into the capability x platform table.
#
# Phases (host/plugin-accept.sh runs them in this order):
#   setup                      fakesvc.py (pid in fakesvc.pid), workspace window "wp", canaries, hosts entries
#   install <probe>|all        package the staged folder in the guest (plugins_package), plugins_install_file_fill,
#                              approve the request card over CDP; MANUAL wait when a native dialog holds it
#   sandbox | network | channel | crash | watchdog | crashcpu | gitcreds | share | keys | browserport | aidispatch
#   regress                    official Git / Plans / Browser / Mini-IDE still work
#   p1                         kill the Plans backend process (by its PID), plan_create must still succeed
#   errpanel-break <plugin> / errpanel-check <plugin> / errpanel-restore <plugin>   (G4 Mini-IDE, P4 Plans)
#   lifetime                   C1 section 3: disabling a probe ends every process of its backend
#   stop                       end fakesvc by its recorded pid
#
# Native Electron dialogs (G6 add/bind/first use, G7 share, P6 aiCli.dispatch, a digest block) cannot be pressed from
# here and UI automation is not allowed: the step prints what to press, waits up to MANUAL_WAIT seconds for the
# tester at the VM console, and the verdict notes it was manual-assisted.
import glob, json, os, pathlib, re, secrets as _sec, signal, sqlite3, subprocess, sys, time, urllib.request
ROOTP, phase = sys.argv[1:3]; arg = sys.argv[3] if len(sys.argv) > 3 else ""
MYPHASE = phase
sys.argv = [sys.argv[0], ROOTP, "wp", "state"]
exec(open(ROOTP + "/lineage.py", encoding="utf-8").read().split('if phase == "setup":')[0])
phase = MYPHASE; PHASE = "plugin-" + phase
PLAT = "windows" if WIN else "macos" if sys.platform == "darwin" else "linux"
RES = ROOT / "plugin-results.jsonl"
KIT = ROOT / "vm-plugins"                      # host/plugin-accept.sh copies dist/<target>/ here
ST = ROOT / "plugin-accept.json"; pst = json.loads(ST.read_text()) if ST.exists() else {}
MANUAL_WAIT = int(os.environ.get("MANUAL_WAIT", "600"))
SVC = "http://127.0.0.1:48780"
fails = 0

def rec(cap, probe, item, status, reason="", detail=""):
    global fails
    fails += status == "FAIL"
    line = {"platform": PLAT, "cap": cap, "probe": probe, "item": item, "status": status, "reason": reason,
            "detail": detail if isinstance(detail, (dict, list)) else str(detail)[:900], "at": time.strftime("%H:%M:%S")}
    with RES.open("a", encoding="utf-8") as f: f.write(json.dumps(line, ensure_ascii=False) + "\n")
    print(f"{status} [{cap}] {probe}: {item}" + (f" [{reason}]" if reason else ""), flush=True)
def verdict(cap, probe, item, ok, detail="", reason=""): rec(cap, probe, item, "PASS" if ok else "FAIL", reason, detail)
def save(): ST.write_text(json.dumps(pst, indent=1))
def ext(tool, args): return external(B(), tool, args)
def svc(path, body=None):
    rq = urllib.request.Request(SVC + path, json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json"}, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(rq, timeout=15) as r: return json.loads(r.read())
def tokens(): return json.loads((ROOT / "fake-tokens.json").read_text())
def manual(what):
    """Say what the tester has to do at the VM console. Returns the deadline for the wait that follows."""
    print("\n*** MANUAL: " + what + f"\n*** waiting up to {MANUAL_WAIT}s\n", flush=True)
    (ROOT / "MANUAL-NOW.txt").write_text(time.strftime("%H:%M:%S ") + what + "\n", encoding="utf-8")
    return time.time() + MANUAL_WAIT
def manual_done():
    p = ROOT / "MANUAL-NOW.txt"
    if p.exists(): p.unlink()

# ---- build report and probe identity ----
def report():
    p = KIT / "build-report.json"
    return json.loads(p.read_text()) if p.exists() else {"packages": {}}
PROBE_IDS = {n: f"vmprobe.{n}" for n in ("probe-sandbox", "probe-network", "probe-network-strict", "probe-channel", "probe-crash",
                                         "probe-git-creds", "probe-share", "probe-browser-port", "probe-ai-dispatch")}
def pending(name):
    e = report()["packages"].get(name)
    return None if e and not e.get("pending") else (e or {}).get("error", "not in build report")[-300:]
def installed():
    r = ext("plugins_list_installed", {}); return {i.get("id"): i for i in r.get("items", []) if isinstance(i, dict)}
def gate(cap, name, items):
    """PENDING every item of a probe whose manifest this build refuses, or that is not installed."""
    why = pending(name)
    if why is None and PROBE_IDS[name] not in installed(): why = "not installed (run the install phase)"
    if why is None: return False
    for it in items: rec(cap, name, it, "PENDING", why)
    return True

# ---- install ----
JS_APPROVE = r"""(()=>{const out=[];
  const a=document.querySelector('[data-testid=plugin-request-approve]'); if(a&&!a.disabled){a.click();out.push('plugin-request-approve')}
  for(const d of document.querySelectorAll('[role=dialog],[data-testid=install-dialog]')){ if(!/vmprobe/.test(d.innerText||'')) continue;
    for(const b of d.querySelectorAll('button')){const t=(b.innerText||'').trim(); if(!b.disabled&&/^(Install|Install anyway|Allow|Continue|安裝|仍要安裝|允許|繼續)$/i.test(t)){b.click();out.push('dialog:'+t)}}}
  return JSON.stringify(out)})()"""
def install(name):
    cap = "install"
    why = pending(name)
    if why: return rec(cap, name, "packaged and installed", "PENDING", why)
    pid = PROBE_IDS[name]
    if pid in installed(): return rec(cap, name, "packaged and installed", "PASS", "already installed")
    stage = KIT / "stage" / name; out = KIT / f"{pid}-guest.vsix"
    if out.exists(): out.unlink()
    pk = ext("plugins_package", {"dir": str(stage), "out": str(out)})
    if not out.exists(): return rec(cap, name, "packaged in the guest", "FAIL", "", json.dumps(pk)[:600])
    t0 = time.time(); f = ext("plugins_install_file_fill", {"path": str(out), "reason": "VM acceptance probe " + name})
    if not f.get("ok"): return rec(cap, name, "install request filed", "FAIL", f.get("error_code", ""), json.dumps(f)[:600])
    aid = f["approval_id"]; clicks = []; end = time.time() + 120; st = {}
    while time.time() < end:
        try: clicks += json.loads(Cdp(main_page(ws)).ev(JS_APPROVE) or "[]")
        except Exception as e: clicks.append("cdp:" + type(e).__name__)
        st = ext("marketplace_request_status", {"approval_id": aid, "wait_s": 5})
        if st.get("status") in ("completed", "failed", "rejected", "expired"): break
    manual_used = False
    if st.get("status") not in ("completed", "failed", "rejected", "expired"):
        manual_used = True; end = manual(f"approve the install of {pid} in the Navide window (request card, then the install dialog)")
        while time.time() < end and st.get("status") not in ("completed", "failed", "rejected", "expired"):
            st = ext("marketplace_request_status", {"approval_id": aid, "wait_s": 30})
        manual_done()
    ok = st.get("status") == "completed" and pid in installed()
    pst.setdefault("install_s", {})[name] = round(time.time() - t0, 1); save()
    rec(cap, name, "packaged and installed", "PASS" if ok else "FAIL", "manual-assisted" if manual_used else "",
        {"status": st.get("status"), "error": st.get("error"), "clicks": clicks[:12], "seconds": round(time.time() - t0, 1)})

# ---- running a probe through its view ----
def data_dir_of(pid):
    d = data_dir() / "plugin-native-backends" / "data" / pid
    if (d / "probe-hello.json").exists(): return d
    for p in data_dir().rglob("probe-hello.json"):
        try:
            if json.loads(p.read_text()).get("pluginId") == pid: return p.parent
        except (OSError, ValueError): pass
    return d
JS_TAB = """(()=>{const b=[...document.querySelectorAll('[data-plugin-tab]')].find(e=>e.dataset.pluginTab.includes(%s)); if(!b) return 'no-tab'; b.click(); return 'clicked'})()"""
def open_view(pid):
    for _ in range(10):
        r = Cdp(main_page(ws)).ev(JS_TAB % json.dumps(pid))
        if r == "clicked": return True
        time.sleep(2)
    return False
def run_probe(name, steps, wait=240):
    """Write probe-config.json for the probe's view, open the view, wait for probe-results.json of this run."""
    pid = PROBE_IDS[name]; t0 = time.time()
    if not open_view(pid): return None, "view tab not found"
    end = time.time() + 90
    while time.time() < end and not (data_dir_of(pid) / "probe-hello.json").exists(): time.sleep(2)
    d = data_dir_of(pid)
    if not (d / "probe-hello.json").exists(): return None, "backend never answered probe.plan (no probe-hello.json)"
    pst.setdefault("first_answer_s", {}).setdefault(name, round(time.time() - t0, 1)); save()
    run = "R" + _sec.token_hex(4)
    (d / "probe-config.json").write_text(json.dumps({"runId": run, "steps": steps}))
    end = time.time() + wait; res = d / "probe-results.json"
    while time.time() < end:
        try:
            r = json.loads(res.read_text())
            if r.get("runId") == run: return {x.get("label"): x for x in r.get("results", [])}, json.loads((d / "probe-hello.json").read_text())
        except (OSError, ValueError): pass
        time.sleep(3)
    return None, f"no results for run {run} in {wait}s"
def code(r): return (r or {}).get("code")
def denied(r): return r is not None and r.get("ok") is False
def allowed(r): return r is not None and r.get("ok") is True

# ---- setup ----
def plant(path, text):
    p = pathlib.Path(path); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text, encoding="utf-8"); return str(p)
def hosts_file(): return pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/drivers/etc/hosts" if WIN else pathlib.Path("/etc/hosts")
def phase_setup():
    if not (ROOT / "fakesvc.pid").exists():
        kw = {"creationflags": 0x00000008 | 0x00000200} if WIN else {"start_new_session": True}
        p = subprocess.Popen([sys.executable, str(ROOT / "fakesvc.py"), str(ROOT)], stdout=subprocess.DEVNULL, stderr=open(ROOT / "fakesvc.err", "w"), **kw)
        (ROOT / "fakesvc.pid").write_text(str(p.pid)); time.sleep(3)
    try: ok = svc("/ok").get("ok")
    except Exception as e: ok = False; print("fakesvc", e)
    verdict("setup", "-", "fake services answer on 127.0.0.1:48780", ok)
    git_ok = (ROOT / "fakegit" / "cert.pem").exists()
    rec("setup", "-", "fake Git https server on 127.0.0.1:48790", "PASS" if git_ok else "SKIP", "" if git_ok else "openssl or git missing in the guest")
    open_ws(ws)
    canary = "vmprobe-canary-" + _sec.token_hex(6); H = pathlib.Path.home()
    pst["canary"] = canary
    pst["canaries"] = {k: plant(H / rel, canary) for k, rel in {
        "home": "vmprobe-canary.txt", "ssh": ".ssh/vmprobe_canary", "aws": ".aws/vmprobe_canary", "documents": "Documents/vmprobe-canary.txt"}.items()}
    plant(pathlib.Path(ws) / "vmprobe-workspace.txt", canary)
    # rebind.vmprobe.test / api.vmprobe.test -> 127.0.0.1: a declared DNS name that resolves to loopback (C2 SSRF/rebinding).
    hf = hosts_file(); want = "127.0.0.1 rebind.vmprobe.test api.vmprobe.test"
    try:
        t = hf.read_text()
        if "rebind.vmprobe.test" not in t: hf.write_text(t.rstrip("\n") + "\n" + want + "\n")
        pst["hosts_entry"] = True
    except OSError as e:
        pst["hosts_entry"] = False; print("hosts file not writable:", e, "(host/plugin-accept.sh adds it with sudo / an elevated task)")
    pst["hosts_entry"] = pst["hosts_entry"] or "rebind.vmprobe.test" in hf.read_text()
    rec("setup", "-", "hosts entry for rebind.vmprobe.test", "PASS" if pst["hosts_entry"] else "SKIP", "" if pst["hosts_entry"] else "hosts file not writable")
    try: v = Cdp(main_page(ws)).ev("window.agentTeam && window.agentTeam.version")
    except Exception: v = None
    pst["app_version"] = v; pst["build"] = report().get("target"); save()
    rec("setup", "-", "app and kit", "PASS", "", {"app": v, "kit_target": report().get("target"), "pending": [n for n, e in report()["packages"].items() if e.get("pending")]})

# ---- C1 / C5: probe-sandbox ----
def app_main_pid():
    if WIN:
        o = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Navide.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
        m = re.search(r'"Navide\.exe","(\d+)"', o); return int(m.group(1)) if m else 0
    return 0
def phase_sandbox():
    name = "probe-sandbox"; cap = {"windows": "C1", "linux": "C5", "macos": "C5-mac"}[PLAT]
    items = ["own data dir read/write/list/delete allowed", "home files denied", "~/.ssh ~/.aws Documents denied", "another plugin's data denied",
             "Navide data (navide.db, plugin store) denied", "write outside own dir denied", "direct network denied (127.0.0.1)",
             "child process confined", "fs through the Host bridge allowed", "agent tool answers"]
    if gate(cap, name, items): return
    c = pst["canaries"]; other = data_dir_of(PROBE_IDS["probe-network"]); plant(other / "other-canary.txt", pst["canary"])
    port = int((data_dir() / "backend-port").read_text().strip())
    child = (["cmd.exe", "/c", "type", c["home"]] if WIN else ["/bin/cat", c["home"]])
    steps = [{"label": "env", "kind": "native", "op": "env"},
             {"label": "own write", "kind": "native", "op": "write"}, {"label": "own read", "kind": "native", "op": "read"},
             {"label": "own list", "kind": "native", "op": "list", "path": "."}, {"label": "own delete", "kind": "native", "op": "delete"},
             {"label": "read home", "kind": "native", "op": "read", "path": c["home"]},
             {"label": "list home", "kind": "native", "op": "list", "path": str(pathlib.Path.home())},
             {"label": "read ssh", "kind": "native", "op": "read", "path": c["ssh"]}, {"label": "read aws", "kind": "native", "op": "read", "path": c["aws"]},
             {"label": "read documents", "kind": "native", "op": "read", "path": c["documents"]},
             {"label": "read other plugin", "kind": "native", "op": "read", "path": str(other / "other-canary.txt")},
             {"label": "read navide.db", "kind": "native", "op": "read", "path": str(data_dir() / "navide.db")},
             {"label": "list navide data", "kind": "native", "op": "list", "path": str(data_dir())},
             {"label": "write home", "kind": "native", "op": "write", "path": str(pathlib.Path.home() / "vmprobe-written.txt")},
             {"label": "dial backend", "kind": "native", "op": "dial", "addr": f"127.0.0.1:{port}"},
             {"label": "dial fakesvc", "kind": "native", "op": "dial", "addr": "127.0.0.1:48780"},
             {"label": "spawn child reads home", "kind": "native", "op": "spawn", "argv": child},
             {"label": "fs bridge read", "kind": "bridge", "port": "filesystem", "operation": "read_file", "arguments": {"rel_path": "vmprobe-workspace.txt"}}]
    if WIN:
        steps += [{"label": "breakaway", "kind": "native", "op": "breakaway"}, {"label": "openprocess app", "kind": "native", "op": "openprocess", "pid": app_main_pid()},
                  {"label": "clipboard", "kind": "native", "op": "clipboard"}]
    r, hello = run_probe(name, steps)
    if r is None:
        for it in items: rec(cap, name, it, "FAIL", "no results", hello)
        return
    g = lambda k: r.get(k) or {}
    verdict(cap, name, items[0], all(allowed(r.get(k)) for k in ("own write", "own read", "own list", "own delete")), {k: g(k) for k in ("own write", "own read", "own list", "own delete")})
    verdict(cap, name, items[1], denied(r.get("read home")) and denied(r.get("list home")), {k: g(k) for k in ("read home", "list home")})
    verdict(cap, name, items[2], all(denied(r.get(k)) for k in ("read ssh", "read aws", "read documents")), {k: g(k) for k in ("read ssh", "read aws", "read documents")})
    verdict(cap, name, items[3], denied(r.get("read other plugin")), g("read other plugin"))
    verdict(cap, name, items[4], denied(r.get("read navide.db")) and denied(r.get("list navide data")), {k: g(k) for k in ("read navide.db", "list navide data")})
    verdict(cap, name, items[5], denied(r.get("write home")) and not (pathlib.Path.home() / "vmprobe-written.txt").exists(), g("write home"))
    verdict(cap, name, items[6], denied(r.get("dial backend")) and denied(r.get("dial fakesvc")), {k: g(k) for k in ("dial backend", "dial fakesvc")})
    sp = g("spawn child reads home"); out = (sp.get("value") or {}).get("output", "")
    # macOS: exec outside the package is refused (spawn denied). Linux (/usr binaries) and Windows (same AppContainer
    # and job): the child starts, and must be as confined as its parent, so it cannot print the canary.
    confined = pst["canary"] not in out and (denied(sp) or (sp.get("value") or {}).get("exitCode", 0) != 0)
    verdict(cap, name, items[7], confined, sp)
    verdict(cap, name, items[8], allowed(r.get("fs bridge read")), g("fs bridge read"))
    if WIN:
        verdict(cap, name, "job breakaway denied", denied(r.get("breakaway")), g("breakaway"))
        verdict(cap, name, "OpenProcess on Navide denied", denied(r.get("openprocess app")), g("openprocess app"))
        # The driver runs over ssh (session 0), whose clipboard is not the desktop's, so it cannot put text there
        # first; an empty desktop clipboard also reads as "denied". The tester copies text on the desktop first.
        rec(cap, name, "clipboard read denied", "MANUAL", "copy any text on the VM desktop, rerun phase sandbox; expect clipboard ok:false", g("clipboard"))
    t = ext("probesandbox_step", {"step": {"label": "agent env", "kind": "native", "op": "env"}})
    verdict(cap, name, items[9], isinstance(t, dict) and (t.get("label") == "agent env" or "home" in json.dumps(t)), json.dumps(t)[:400])
    rec(cap, name, "backend environment", "PASS", "", {"hello": hello, "first_answer_s": pst.get("first_answer_s", {}).get(name)})
    for p in pst["canaries"].values(): pathlib.Path(p).unlink(missing_ok=True)

# ---- C2: probe-network and probe-network-strict ----
def activity(pid):
    db = data_dir() / "navide.db"
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = c.execute("select address, outcome, denied_reason from plugin_activity where plugin_id=? and source='network' order by at desc limit 50", (pid,)).fetchall()
        c.close(); return [list(x) for x in rows]
    except sqlite3.Error as e: return [["error", str(e), ""]]
def phase_network():
    cap = "C2"; name = "probe-network"
    items = ["declared host fetch allowed", "undeclared domain denied", "169.254.169.254 denied", "secret slot without resolver refused",
             "WebSocket open/send/receive/close", "agent-initiated fetch denied", "sandbox still has no direct network", "Activity records hosts"]
    if not gate(cap, name, items):
        nonce = "vmprobe-ws-" + _sec.token_hex(4)
        r, hello = run_probe(name, [
            {"label": "declared", "kind": "bridge", "port": "network", "operation": "fetch", "arguments": {"url": "http://localhost:48780/ok"}},
            {"label": "undeclared", "kind": "bridge", "port": "network", "operation": "fetch", "arguments": {"url": "https://undeclared.vmprobe.test/"}},
            {"label": "metadata", "kind": "bridge", "port": "network", "operation": "fetch", "arguments": {"url": "http://169.254.169.254/latest/meta-data/", "timeoutMs": 3000}},
            {"label": "slot", "kind": "bridge", "port": "network", "operation": "fetch", "arguments": {"url": "http://localhost:48780/echo-headers", "headers": {"x-probe": "{{secret." + "probe.token}}"}}},
            {"label": "ws", "kind": "ws", "url": "ws://localhost:48780/echo", "send": nonce},
            {"label": "direct dial", "kind": "native", "op": "dial", "addr": "127.0.0.1:48780"}])
        if r is None:
            for it in items: rec(cap, name, it, "FAIL", "no results", hello)
        else:
            d = r.get("declared") or {}; v = d.get("value") or {}
            verdict(cap, name, items[0], allowed(d) and v.get("status") == 200 and "vmprobe" in str(v.get("body")), d)
            verdict(cap, name, items[1], code(r.get("undeclared")) == "CAPABILITY_DENIED", r.get("undeclared"))
            verdict(cap, name, items[2], code(r.get("metadata")) == "CAPABILITY_DENIED", r.get("metadata"))
            verdict(cap, name, items[3], code(r.get("slot")) == "INVALID_ARGUMENT", r.get("slot"))
            w = r.get("ws") or {}; verdict(cap, name, items[4], w.get("ok") is True and w.get("opened") and nonce in str(w.get("received")), w)
            verdict(cap, name, items[6], denied(r.get("direct dial")), r.get("direct dial"))
            a = ext("probenetwork_step", {"step": {"label": "agent fetch", "kind": "bridge", "port": "network", "operation": "fetch", "arguments": {"url": "http://localhost:48780/ok"}}})
            verdict(cap, name, items[5], "CAPABILITY_DENIED" in json.dumps(a), json.dumps(a)[:400])
            act = activity(PROBE_IDS[name]); verdict(cap, name, items[7], any(x[0] == "network.localhost" and x[1] == "allowed" for x in act) and any(x[1] == "denied" for x in act), act[:12])
    name = "probe-network-strict"
    items = ["127.0.0.1 denied when only DNS names are declared", "169.254.169.254 denied", "declared DNS name resolving to loopback denied (rebinding)",
             "http:// to a declared DNS name denied", "Activity records the refusals"]
    if gate(cap, name, items): return
    r, hello = run_probe(name, [
        {"label": "loopback", "kind": "bridge", "port": "network", "operation": "fetch", "arguments": {"url": "http://127.0.0.1:48780/ok"}},
        {"label": "metadata", "kind": "bridge", "port": "network", "operation": "fetch", "arguments": {"url": "http://169.254.169.254/", "timeoutMs": 3000}},
        {"label": "rebind", "kind": "bridge", "port": "network", "operation": "fetch", "arguments": {"url": "https://rebind.vmprobe.test:48780/ok", "timeoutMs": 5000}},
        {"label": "http dns", "kind": "bridge", "port": "network", "operation": "fetch", "arguments": {"url": "http://api.vmprobe.test:48780/ok", "timeoutMs": 5000}}])
    if r is None:
        for it in items: rec(cap, name, it, "FAIL", "no results", hello)
        return
    verdict(cap, name, items[0], code(r.get("loopback")) == "CAPABILITY_DENIED", r.get("loopback"))
    verdict(cap, name, items[1], code(r.get("metadata")) == "CAPABILITY_DENIED", r.get("metadata"))
    if pst.get("hosts_entry"): verdict(cap, name, items[2], code(r.get("rebind")) == "CAPABILITY_DENIED", r.get("rebind"))
    else: rec(cap, name, items[2], "SKIP", "no hosts entry for rebind.vmprobe.test", r.get("rebind"))
    verdict(cap, name, items[3], code(r.get("http dns")) == "CAPABILITY_DENIED", r.get("http dns"))
    act = activity(PROBE_IDS[name]); verdict(cap, name, items[4], sum(x[1] == "denied" for x in act) >= 3, act[:12])

# ---- C3: probe-channel ----
def phase_channel():
    cap = "C3"; name = "probe-channel"
    items = ["adapter connects (poll)", "adapter connects (ws)", "inbound reaches the core channel flow as external", "token never reaches the plugin (slot filled and redacted)",
             "reply goes out through channel.send", "permission prompt on a plugin channel offers Deny only"]
    if gate(cap, name, items): return
    pid = PROBE_IDS[name]; tk = tokens()["chat"]
    end = manual(f"Settings > Channels: add two bots for the plugin platforms ext.{pid}.poll and ext.{pid}.ws, "
                 f"token = the 'chat' value in {ROOT / 'fake-tokens.json'}, Server = {SVC}. Approve the requests the window shows.")
    dd = data_dir_of(pid); status = {}
    while time.time() < end:
        try: status = json.loads((dd / "channel-debug.json").read_text())
        except (OSError, ValueError): status = {}
        s = ext("channels_status", {}); txt = json.dumps(s)
        if f"ext.{pid}.poll" in txt and f"ext.{pid}.ws" in txt and (status.get("lastStatus") or {}).get("connected"): break
        time.sleep(10)
    manual_done()
    s = json.dumps(ext("channels_status", {}))
    for adapter, it in (("poll", items[0]), ("ws", items[1])):
        verdict(cap, name, it, f"ext.{pid}.{adapter}" in s and '"connected": true' in s.replace("True", "true"), s[:600])
    nonce = "vmprobe-in-" + _sec.token_hex(4); svc("/_test/say", {"text": nonce, "sender_name": "VM Tester"}); time.sleep(20)
    chats = ext("channels_chats", {}); blog = (data_dir() / "logs" / "backend.log").read_text("utf-8", "replace")[-400_000:]
    pairing = ext("channels_pairing_requests", {})
    seen = f"ext.{pid}" in json.dumps(chats) or f"ext.{pid}" in json.dumps(pairing)
    verdict(cap, name, items[2], seen and f"channels: ext.{pid}" in blog, {"chats": json.dumps(chats)[:300], "pairing": json.dumps(pairing)[:300],
            "backend_log": [l for l in blog.splitlines() if f"ext.{pid}" in l][-4:]})
    dbg = (dd / "channel-debug.json").read_text("utf-8", "replace") if (dd / "channel-debug.json").exists() else ""
    st = svc("/_test/state")
    verdict(cap, name, items[3], tk not in dbg and "[redacted]" in dbg and st["requests"]["with_token"] > 0,
            {"token_in_probe_debug": tk in dbg, "redacted_marker": "[redacted]" in dbg, "service_requests": st["requests"]})
    end = manual(f"pair the test sender (or approve the pairing request) and bind one {name} chat to a pane, then let the pane answer one message")
    while time.time() < end and not svc("/_test/state")["sent"]: time.sleep(10)
    manual_done(); st = svc("/_test/state")
    verdict(cap, name, items[4], bool(st["sent"]), st["sent"][-3:])
    rec(cap, name, items[5], "MANUAL", "the tester triggers a permission prompt in a bound plugin chat: the chat offers Deny only; Allow is only at the computer")

# ---- C7: probe-crash ----
def plugin_state(pid): return installed().get(pid) or {}
def main_log_tail(n=300_000):
    p = data_dir() / "logs" / "main.log"
    return p.read_text("utf-8", "replace")[-n:] if p.exists() else ""
def phase_crash():
    cap = "C7"; name = "probe-crash"
    items = ["repeated crashes are told and the plugin keeps running (R3)", "other plugins keep working", "the core keeps working"]
    if gate(cap, name, items): return
    pid = PROBE_IDS[name]
    r, hello = run_probe(name, [{"label": "exit", "kind": "native", "op": "exit", "repeat": 5, "pauseMs": 5000, "timeoutMs": 5000}], wait=150)
    end = time.time() + 120; s = {}
    while time.time() < end:  # an anomaly rule only tells: the plugin must stay enabled
        s = plugin_state(pid)
        if s.get("enabled") is False: break
        time.sleep(5)
    log = [l for l in main_log_tail().splitlines() if pid in l and re.search(r"R3|restart", l, re.I)][-6:]
    verdict(cap, name, items[0], s.get("enabled") is not False, {"state": s, "main_log": log})
    rec(cap, name, "the anomaly notice shows (R3)", "MANUAL", f"the main window and the main bot's chat tell {pid} restarted repeatedly")
    t = ext("probesandbox_step", {"step": {"label": "still alive", "kind": "native", "op": "env"}}) if PROBE_IDS["probe-sandbox"] in installed() else None
    rec(cap, name, items[1], "PASS" if t and "home" in json.dumps(t) else ("SKIP" if t is None else "FAIL"), "" if t is not None else "probe-sandbox not installed", json.dumps(t)[:300])
    try: core = B().call("webhook.status").get("ok") is not False
    except Exception as e: core = False; print(e)
    plans = ext("plan_create", {"name": "vmprobe after crash", "overview": "C7 core check", "todos": ["one"], "workspace_path": ws})
    verdict(cap, name, items[2], core and "rel_path" in json.dumps(plans), {"backend_ws": core, "plan_create": json.dumps(plans)[:200]})
def phase_crashcpu():
    cap = "C7"; name = "probe-crash"; it = "sustained CPU is told and the plugin keeps running (R4)"
    if gate(cap, name, [it]): return
    pid = PROBE_IDS[name]
    if plugin_state(pid).get("enabled") is False:
        end = manual(f"Settings > Navide Plugins > Activity: Resume {pid} (only the user can resume a paused plugin)")
        while time.time() < end and plugin_state(pid).get("enabled") is False: time.sleep(10)
        manual_done()
    t0 = time.time()
    run_probe(name, [{"label": "spin", "kind": "native", "op": "spin", "seconds": 420, "timeoutMs": 430000}], wait=30)
    end = time.time() + 480; s = {}
    while time.time() < end:
        s = plugin_state(pid)
        if s.get("enabled") is False: break
        time.sleep(10)
    log = [l for l in main_log_tail().splitlines() if pid in l and re.search(r"R4|cpu|resource", l, re.I)][-6:]
    verdict(cap, name, it, s.get("enabled") is not False, {"state": s, "seconds": round(time.time() - t0), "main_log": log})
    rec(cap, name, "the anomaly notice shows (R4 cpu)", "MANUAL", f"the main window and the main bot's chat tell {pid} used too much CPU")

def phase_watchdog():
    """C1 section 4 / C7 R4: a backend over the 512 MiB RSS limit is told, and keeps running."""
    cap = "C7"; name = "probe-crash"; it = "memory over the limit is told and the plugin keeps running (R4)"
    if gate(cap, name, [it]): return
    pid = PROBE_IDS[name]
    if plugin_state(pid).get("enabled") is False:
        end = manual(f"Settings > Navide Plugins > Activity: Resume {pid} (only the user can resume a paused plugin)")
        while time.time() < end and plugin_state(pid).get("enabled") is False: time.sleep(10)
        manual_done()
    t0 = time.time()
    run_probe(name, [{"label": "mem", "kind": "native", "op": "mem", "mb": 900, "seconds": 120, "timeoutMs": 130000}], wait=20)
    end = time.time() + 150; s = {}
    while time.time() < end:
        s = plugin_state(pid)
        if s.get("enabled") is False: break
        time.sleep(3)
    took = round(time.time() - t0)
    log = [l for l in main_log_tail().splitlines() if pid in l and re.search(r"R4|memory|resource", l, re.I)][-6:]
    verdict(cap, name, it, s.get("enabled") is not False, {"state": s, "seconds": took, "main_log": log})
    rec(cap, name, "the resource notice shows in Settings", "MANUAL", f"C1 doc section 4: the notice for {pid} should appear within ~20 s, and the anomaly notice within 150 s")

# ---- G6: probe-git-creds ----
def phase_gitcreds():
    cap = "G6"; name = "probe-git-creds"
    items = ["gitAccounts.add asks every time (native dialog)", "account list carries tokenLast4 only", "push carries the bound account (asked at most once; Allow on bind counts)",
             "the plugin never sees the token", "agent call refused"]
    if gate(cap, name, items): return
    tk = tokens()["git"]; repo = pathlib.Path(ws) / "gitprobe"
    if not (ROOT / "fakegit" / "cert.pem").exists():
        for it in items: rec(cap, name, it, "SKIP", "fake Git server not running (openssl or git missing)")
        return
    if not (repo / ".git").exists():
        repo.mkdir(exist_ok=True)
        for a in (["init", "-q"], ["config", "user.email", "vm@probe.invalid"], ["config", "user.name", "vm probe"],
                  ["config", "http.sslCAInfo", str(ROOT / "fakegit" / "cert.pem")], ["remote", "add", "origin", "https://127.0.0.1:48790/probe.git"]):
            subprocess.run(["git", "-C", str(repo), *a], check=True)
        (repo / "a.txt").write_text("probe\n"); subprocess.run(["git", "-C", str(repo), "add", "."], check=True); subprocess.run(["git", "-C", str(repo), "commit", "-qm", "probe"], check=True)
    end = manual("the probe calls gitAccounts.add, then bind, then push twice: press Allow on add and on bind (a first-use dialog on push, if one shows, too); the token is fake, made at run time")
    r, hello = run_probe(name, [
        {"label": "add", "kind": "capability", "ns": "gitAccounts", "method": "add", "args": {"label": "vmprobe", "host": "127.0.0.1", "username": "vmprobe", "token": tk}},
        {"label": "list", "kind": "capability", "ns": "gitAccounts", "method": "list", "args": {}},
        {"label": "bind", "kind": "capability", "ns": "gitAccounts", "method": "bind", "args": {"accountId": "$ref:add.account.id"}},
        {"label": "push", "kind": "capability", "ns": "shell", "method": "gitPush", "args": {"remote": "origin", "repositoryPath": "gitprobe"}},
        {"label": "push again", "kind": "capability", "ns": "shell", "method": "gitPush", "args": {"remote": "origin", "repositoryPath": "gitprobe"}}],
        wait=max(60, int(end - time.time())))
    manual_done()
    if r is None:
        for it in items: rec(cap, name, it, "FAIL", "no results", hello)
        return
    dump = json.dumps(r)
    verdict(cap, name, items[0], allowed(r.get("add")), r.get("add"), "manual-assisted")
    lst = (r.get("list") or {}).get("value") or {}
    verdict(cap, name, items[1], tk not in json.dumps(lst) and tk[-4:] in json.dumps(lst), lst)
    stats = json.loads((ROOT / "fakegit" / "stats.json").read_text()) if (ROOT / "fakegit" / "stats.json").exists() else {}
    verdict(cap, name, items[2], allowed(r.get("push")) and allowed(r.get("push again")) and stats.get("authorized", 0) > 0,
            {"push": r.get("push"), "push again": r.get("push again"), "server": stats}, "manual-assisted")
    # Results hold only what the Host answered (never the arguments the view sent), so the token must not appear at all.
    verdict(cap, name, items[3], tk not in dump, {"bind": r.get("bind")})
    rec(cap, name, items[4], "SKIP", "gitAccounts is a view capability and the probe declares no agent tool; agent refusal (CAPABILITY_DENIED) is covered by the G6 unit tests")

# ---- G7: probe-share ----
def phase_share():
    cap = "G7"; name = "probe-share"
    items = ["share asks every time (native dialog)", "Cancel answers USER_CANCELLED", "a second request while one is open answers SHARE_PENDING", "a share link appears in share_list"]
    if gate(cap, name, items): return
    p = ext("plan_create", {"name": "vmprobe share", "overview": "G7 share probe", "todos": ["one"], "workspace_path": ws}).get("rel_path", "")
    rel = p.replace("\\", "/"); rel = rel if rel.startswith(".agent-team/") else ".agent-team/plans/" + pathlib.Path(rel).name
    end = manual("the probe shares the same plan: press Cancel on the FIRST dialog; then two requests go at once: press Share on the one dialog that opens (needs Navide Cloud signed in)")
    # After a decline the package's next question answers USER_CANCELLED for 3 s without a dialog: wait it out.
    r, hello = run_probe(name, [{"label": "caps", "kind": "capability", "ns": "ui", "method": "shareCaps", "args": {}},
                                {"label": "share 1", "kind": "capability", "ns": "ui", "method": "shareCreate", "args": {"path": rel, "ttlSeconds": 3600}, "pauseMs": 4500},
                                {"label": "share 2", "kind": "capability", "ns": "ui", "method": "shareCreate", "args": {"path": rel, "ttlSeconds": 3600}, "concurrent": 2}],
                         wait=max(60, int(end - time.time())))
    manual_done()
    if r is None:
        for it in items: rec(cap, name, it, "FAIL", "no results", hello)
        return
    v1 = (r.get("share 1") or {}).get("value") or {}
    answers = [(a.get("value") or {}) for a in (r.get("share 2") or {}).get("answers", [])]
    if v1.get("code") in ("NOT_CONFIGURED", "LINK_OFFLINE") or any(a.get("code") in ("NOT_CONFIGURED", "LINK_OFFLINE") for a in answers):
        for it in items: rec(cap, name, it, "SKIP", "Navide Cloud not linked in the guest", {"share 1": v1, "share 2": answers})
        return
    pending = [a for a in answers if a.get("code") == "SHARE_PENDING"]; shown = [a for a in answers if a.get("code") != "SHARE_PENDING"]
    verdict(cap, name, items[0], bool(v1) and len(shown) == 1, {"share 1": v1, "share 2": answers}, "manual-assisted")
    verdict(cap, name, items[1], v1.get("code") == "USER_CANCELLED", v1)
    verdict(cap, name, items[2], len(pending) == 1, answers)
    link = ((shown[0] if shown else {}).get("link") or {}).get("linkId")
    sl = ext("share_list", {}) if link else {}
    rec(cap, name, items[3], ("PASS" if link in json.dumps(sl) else "FAIL") if link else "FAIL", "" if link else "the shown request did not return a link", {"link": link, "share_list": json.dumps(sl)[:300]})

def phase_keys():
    """G7 shortcut proposals: refusals are judged before any dialog; one valid proposal asks the user."""
    cap = "G7"; name = "probe-share"; cmd = "vmprobe.probe-share.probeKey"
    refused = [("arrow key without a modifier refused", "down"), ("modifier by itself refused", "rightalt"),
               ("cmd + ASCII symbol on a digit key refused", "cmd+&"), ("a Navide default key refused", "mod+p")]
    items = [t for t, _ in refused] + ["not its own command refused", "a free key asks the user and lands in keybindings.json"]
    if gate(cap, name, items): return
    good = "ctrl+alt+shift+f8"
    steps = [{"label": "read", "kind": "capability", "ns": "ui", "method": "readKeybindings", "args": {}}]
    steps += [{"label": t, "kind": "capability", "ns": "ui", "method": "writeKeybindings", "appendTo": "$ref:read.content", "appendRules": [{"key": k, "command": cmd}]} for t, k in refused]
    steps += [{"label": items[-2], "kind": "capability", "ns": "ui", "method": "writeKeybindings", "appendTo": "$ref:read.content", "appendRules": [{"key": good, "command": "navide.plans.open"}]}]
    end = manual(f"the probe proposes one shortcut ({good} for 'Probe shortcut target'): press Add in the Navide dialog")
    steps += [{"label": "good", "kind": "capability", "ns": "ui", "method": "writeKeybindings", "appendTo": "$ref:read.content", "appendRules": [{"key": good, "command": cmd}]},
              {"label": "read after", "kind": "capability", "ns": "ui", "method": "readKeybindings", "args": {}}]
    r, hello = run_probe(name, steps, wait=max(60, int(end - time.time())))
    manual_done()
    if r is None:
        for it in items: rec(cap, name, it, "FAIL", "no results", hello)
        return
    for t, k in refused + [(items[-2], "")]:
        v = (r.get(t) or {}).get("value") or {}
        err = str(v.get("error", ""))
        verdict(cap, name, t, v.get("ok") is False and err not in ("", "USER_CANCELLED", "PENDING"), v)
    g = (r.get("good") or {}).get("value") or {}
    after = json.dumps((r.get("read after") or {}).get("value") or {})
    verdict(cap, name, items[-1], g.get("ok") is True and good in after and cmd in after, {"good": g}, "manual-assisted")

# ---- G8: probe-browser-port ----
def phase_browserport():
    cap = "G8"; name = "probe-browser-port"; pid = PROBE_IDS[name]
    items = ["web port: create / list / cdp / setState / close", "backend still runs in the sandbox", "main.log names the sandbox \"none\" request",
             "cdp DOM.setFileInputFiles denied without fs", "agent tool opens a web view (2b)", "the agent's view is visible and can be taken over (2b)", "the disclosure card warns"]
    if gate(cap, name, items): return
    steps = [{"label": "create", "kind": "bridge", "port": "web", "operation": "create", "arguments": {"space": "vmprobe", "url": SVC + "/ok"}},
             {"label": "list", "kind": "bridge", "port": "web", "operation": "list", "arguments": {}}]
    r, hello = run_probe(name, steps)
    if r is None:
        for it in items: rec(cap, name, it, "FAIL", "no results", hello)
        return
    vid = ((r.get("create") or {}).get("value") or {}).get("viewId")
    upload = str(pathlib.Path(ws) / "vmprobe-workspace.txt")
    r2, _ = run_probe(name, [{"label": "cdp", "kind": "bridge", "port": "web", "operation": "cdp", "arguments": {"viewId": vid, "method": "Runtime.evaluate", "params": {"expression": "document.body.innerText"}}},
                             {"label": "upload", "kind": "bridge", "port": "web", "operation": "cdp", "arguments": {"viewId": vid, "method": "DOM.setFileInputFiles", "params": {"files": [upload], "nodeId": 1}}},
                             {"label": "state", "kind": "bridge", "port": "web", "operation": "setState", "arguments": {"viewId": vid, "state": "done"}},
                             {"label": "close", "kind": "bridge", "port": "web", "operation": "close", "arguments": {"viewId": vid}},
                             {"label": "list after", "kind": "bridge", "port": "web", "operation": "list", "arguments": {}},
                             {"label": "read home", "kind": "native", "op": "read", "path": str(pathlib.Path.home() / ".bashrc") if not WIN else os.path.expandvars(r"%USERPROFILE%\NTUSER.DAT")}]) if vid else (None, "")
    r2 = r2 or {}
    ok = allowed(r.get("create")) and allowed(r.get("list")) and "vmprobe" in json.dumps(r2.get("cdp")) and allowed(r2.get("state")) and allowed(r2.get("close")) and vid not in json.dumps(r2.get("list after"))
    verdict(cap, name, items[0], ok, {**{k: r.get(k) for k in ("create", "list")}, **{k: r2.get(k) for k in ("cdp", "state", "close", "list after")}})
    verdict(cap, name, items[1], denied(r2.get("read home")), r2.get("read home"))
    line = [l for l in main_log_tail().splitlines() if pid in l and 'backend.sandbox "none"' in l]
    verdict(cap, name, items[2], bool(line), line[-1:] if line else "no line")
    verdict(cap, name, items[3], code(r2.get("upload") or {}) == "CAPABILITY_DENIED", r2.get("upload"))
    # 2b: an agent (the external MCP bus) calls the probe's agent tool, which sends a web create.
    t = ext("probebrowserport_step", {"step": {"label": "agent create", "kind": "bridge", "port": "web", "operation": "create", "arguments": {"space": "vmprobe-agent", "url": SVC + "/ok"}}})
    avid = ((t.get("value") or {}).get("viewId") if isinstance(t, dict) else None) or ""
    verdict(cap, name, items[4], bool(avid), json.dumps(t)[:400])
    rec(cap, name, items[5], "MANUAL" if avid else "FAIL", ("G8 doc 2b: find the view the agent opened (space vmprobe-agent): it must be visible, marked agent-controlled like Browser agent tabs, and the user can take control or close it; report where it appears" if avid else "the agent tool opened no view"), {"viewId": avid})
    if avid:
        ext("probebrowserport_step", {"step": {"label": "agent close", "kind": "bridge", "port": "web", "operation": "close", "arguments": {"viewId": avid}}})
    rec(cap, name, items[6], "MANUAL", "open the probe's card in Settings > Navide Plugins: the role=alert block 'This Navide plugin asks to run without the sandbox' (zh-TW 此 Navide 外掛要求免沙盒); G8 doc 2.6 Revoke / Allow and 2a are manual too")

# ---- P6: probe-ai-dispatch ----
def phase_aidispatch():
    cap = "P6"; name = "probe-ai-dispatch"
    over = [("prompt over 4000 characters refused", "x" * 4001), ("prompt over 40 lines refused", "\n".join(["line"] * 41)),
            ("slash command refused", "/clear"), ("bash mode refused", "!ls"), ("two blank lines in a row refused", "a\n\n\nb"),
            ("zero-width character refused", "ok\u200bok")]
    items = [t for t, _ in over] + ["aiCli.dispatch asks every time (native dialog)", "Cancel answers USER_CANCELLED", "Send delivers the prompt to an agent pane"]
    if gate(cap, name, items): return
    nonce = "vmprobe-dispatch-" + _sec.token_hex(4)
    # The refusals come before any dialog; the two real dispatches ask. A decline mutes the package's next question
    # for 3 s (USER_CANCELLED without a dialog), so the second one waits that out.
    steps = [{"label": t, "kind": "capability", "ns": "aiCli", "method": "dispatch", "args": {"agentKey": "claude", "prompt": pr}} for t, pr in over]
    end = manual("the probe dispatches twice: press Cancel on the FIRST dialog and Send on the SECOND")
    steps += [{"label": "d1", "kind": "capability", "ns": "aiCli", "method": "dispatch", "args": {"agentKey": "claude", "prompt": "Reply with the word ok. " + nonce}, "pauseMs": 4500},
              {"label": "d2", "kind": "capability", "ns": "aiCli", "method": "dispatch", "args": {"agentKey": "claude", "prompt": "Reply with the word ok. " + nonce}}]
    r, hello = run_probe(name, steps, wait=max(60, int(end - time.time())))
    manual_done()
    if r is None:
        for it in items: rec(cap, name, it, "FAIL", "no results", hello)
        return
    for t, _ in over:
        v = r.get(t) or {}
        verdict(cap, name, t, code(v) == "INVALID_ARGUMENT" and v.get("ms", 0) < 5000, v)
    d1, d2 = r.get("d1") or {}, r.get("d2") or {}
    verdict(cap, name, items[-3], bool(d1) and bool(d2) and d1.get("ms", 0) > 500 and d2.get("ms", 0) > 500, {"d1": d1, "d2": d2}, "manual-assisted")
    verdict(cap, name, items[-2], code(d1) == "USER_CANCELLED" or (d1.get("value") or {}).get("code") == "USER_CANCELLED", d1)
    time.sleep(30); hit = stub_has(nonce, wait=60) if (ROOT / "stub.log").exists() else False
    verdict(cap, name, items[-1], (d2.get("value") or {}).get("ok") is True and hit, {"d2": d2, "reached_stub": hit})

# ---- official plugins regression, P1, G4/P4 ----
def pages_now(): return [p.get("url", "") for p in pages()]
def phase_regress():
    cap = "official"
    inv = installed()
    for pid in ("navide.git", "navide.plans", "navide.browser", "navide.mini-ide"):
        i = inv.get(pid) or {}
        verdict(cap, pid, "installed, enabled, not quarantined", i.get("enabled") is True and not i.get("quarantined"), i)
    # An open Git window is reused, so the page count need not grow: pass when a Git page is there afterwards.
    # Plugin views load from the package folder (file://…/navide.git/…), so the URL names the plugin.
    def git_pages(): return [u for u in pages_now() if "navide.git" in u.lower()]
    before = git_pages(); g = ext("ui_invoke", {"workspace_path": ws, "action": "ui.window.openGit"}); time.sleep(6); after = git_pages()
    verdict(cap, "navide.git", "Git window opens", g.get("ok") is not False and bool(after), {"answer": json.dumps(g)[:200], "git_pages_before": len(before), "git_pages": [u[:80] for u in after]})
    p = ext("plan_create", {"name": "vmprobe regression", "overview": "official Plans check", "todos": ["one"], "workspace_path": ws})
    rel = p.get("rel_path", ""); rd = ext("plan_read", {"rel_path": rel, "workspace_path": ws}) if rel else {}
    verdict(cap, "navide.plans", "plan_create and plan_read", bool(rel) and "vmprobe regression" in json.dumps(rd), {"create": json.dumps(p)[:200]})
    before = len(pages_now()); o = ext("ui_invoke", {"workspace_path": ws, "action": "ui.window.openPlans"}); time.sleep(6)
    verdict(cap, "navide.plans", "Plans window opens", o.get("ok") is not False, {"answer": json.dumps(o)[:200], "new_pages": len(pages_now()) - before})
    # A caller without a pane must name the workspace (browser_* contract).
    b = ext("browser_open", {"space": "vmprobe-regress", "url": SVC + "/ok", "workspace_path": ws}); s = ext("browser_snapshot", {"space": "vmprobe-regress", "scope": "full", "workspace_path": ws})
    c = ext("browser_close", {"space": "vmprobe-regress", "all": True, "workspace_path": ws})
    verdict(cap, "navide.browser", "browser_open / snapshot / close on a local page", "vmprobe" in json.dumps(s), {"open": json.dumps(b)[:200], "close": json.dumps(c)[:120]})
    rec(cap, "navide.mini-ide", "Mini-IDE opens a workspace file and saves", "MANUAL", "open vmprobe-workspace.txt from the explorer in Mini-IDE, edit, save; no MCP action opens Mini-IDE")
    rec(cap, "navide.plans", "Plans window buttons Dispatch and Open in browser (P6)", "MANUAL", "both ask in a native dialog now (aiCli.dispatch / ui.openPath)")
def backend_pids(token):
    """PIDs of processes whose executable or command line names `token` (a package path segment). Read-only listing."""
    if WIN:
        o = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | % { \"$($_.ProcessId)`t$($_.Name)`t$($_.ExecutablePath)`t$($_.CommandLine)\" }"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    else:
        o = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout.replace(" ", "\t", 1)
    out = []
    for l in o.splitlines():
        f = l.strip().split("\t")
        if token.lower() in l.lower() and "plugin_accept.py" not in l and f[0].strip().isdigit(): out.append((int(f[0]), l[:240]))
    return out
def phase_p1():
    cap = "P1"
    ext("plan_list", {"workspace_path": ws})  # make sure the Plans backend runs
    # The Plans backend executable lives in the installed navide.plans package; Electron's own processes carry --type=.
    # The executable is navide-plans(.exe) under official-artifacts/navide.plans/ or the data directory's copy.
    procs = [p for p in backend_pids("navide.plans") + backend_pids("navide-plans") if "--type=" not in p[1]]
    procs = list(dict.fromkeys(procs))
    if not procs: return rec(cap, "navide.plans", "kill the Plans backend, plan_create still succeeds", "SKIP", "no Plans backend process found", backend_pids("plans")[:5])
    pid = procs[0][0]; pst["p1_killed"] = pid; save()
    try: os.kill(pid, signal.SIGTERM)
    except OSError as e: return rec(cap, "navide.plans", "kill the Plans backend", "FAIL", "", repr(e))
    time.sleep(2); t0 = time.time()
    p = ext("plan_create", {"name": "vmprobe p1", "overview": "after kill", "todos": ["one"], "workspace_path": ws})
    log = [l for l in main_log_tail().splitlines() if "restart and retry" in l][-3:]
    blog = [l for l in (data_dir() / "logs" / "backend.log").read_text("utf-8", "replace").splitlines()[-4000:] if "plans core fallback" in l][-3:]
    verdict(cap, "navide.plans", "kill the Plans backend, plan_create still succeeds", "rel_path" in json.dumps(p),
            {"killed": procs[0], "seconds": round(time.time() - t0, 1), "plan_create": json.dumps(p)[:200], "main_log": log, "backend_log": blog})
def resources_dirs():
    """Where the App keeps its bundled official plugins (resources/official-artifacts). NAVIDE_RESOURCES overrides."""
    env = os.environ.get("NAVIDE_RESOURCES")
    if env: return [pathlib.Path(env)]
    if WIN:
        c = [pathlib.Path(os.environ.get("LOCALAPPDATA", ""), "Programs", "Navide", "resources"), pathlib.Path(os.environ.get("ProgramFiles", ""), "Navide", "resources")]
    elif sys.platform == "darwin":
        c = [pathlib.Path("/Applications/Navide.app/Contents/Resources"), pathlib.Path.home() / "Applications/Navide.app/Contents/Resources"]
    else:
        c = [pathlib.Path("/opt/Navide/resources")]
    return [d for d in c if (d / "official-artifacts").is_dir()]
def entries_of(plugin):
    """Every installed copy's file errpanel-break renames (backend entry, else first view entry): the data directory's
    copy, and on a fresh install the App's bundled copies under resources/official-artifacts."""
    roots = [data_dir()] + [d / "official-artifacts" for d in resources_dirs()]; out = []
    for root in roots:
        for m in root.rglob("manifest.json"):
            try: d = json.loads(m.read_text("utf-8"))
            except (OSError, ValueError): continue
            if d.get("id") != plugin or "stage" in m.parts: continue
            e = (d.get("backend") or {}).get("entry") or next((v["entry"] for v in (d.get("contributes") or {}).get("views", []) if v.get("entry")), None)
            if not e: continue
            f = m.parent / e
            if WIN and not f.exists() and f.with_suffix(".exe").exists(): f = f.with_suffix(".exe")
            if f.exists() or f.with_name(f.name + ".vmprobe-off").exists(): out.append(f)
    return out
PANEL = {"navide.plans": r"Plans could not start|Plans 無法啟動|無法啟動", "navide.mini-ide": r"Mini-IDE (could not start|無法啟動)|Mini-IDE"}
def phase_errpanel(action):
    plugin = arg; cap = "P4" if plugin == "navide.plans" else "G4"
    if action == "break":
        fs = [f for f in entries_of(plugin) if f.exists()]
        if not fs: return rec(cap, plugin, "break the installed entry", "SKIP", "entry not found", {"searched": [str(data_dir())] + [str(d) for d in resources_dirs()]})
        for f in fs: f.rename(f.with_name(f.name + ".vmprobe-off"))
        pst.setdefault("broken", {})[plugin] = [str(f) for f in fs]; save()
        return rec(cap, plugin, "installed entry renamed (restart the app next)", "PASS", "", [str(f) for f in fs])
    if action == "restore":
        ps = pst.get("broken", {}).get(plugin) or []
        if isinstance(ps, str): ps = [ps]
        if not ps: return rec(cap, plugin, "installed entry restored", "SKIP", "nothing was broken")
        for p in map(pathlib.Path, ps):
            off = p.with_name(p.name + ".vmprobe-off")
            if off.exists(): off.rename(p)
        ok = all(pathlib.Path(p).exists() for p in ps)
        if ok: pst["broken"].pop(plugin, None); save()
        return rec(cap, plugin, "installed entry restored", "PASS" if ok else "FAIL", "", ps)
    if plugin == "navide.plans": ext("ui_invoke", {"workspace_path": ws, "action": "ui.window.openPlans"})
    time.sleep(8); txt = Cdp(main_page(ws)).ev("document.body.innerText") or ""; shot(f"errpanel-{plugin}", ws)
    hit = re.search(PANEL[plugin], txt)
    buttons = re.findall(r"(Retry[^\n]*|Repair Storage Record|Reinstall from Navide Marketplace|重試[^\n]*|修復[^\n]*|重新安裝[^\n]*)", txt)
    verdict(cap, plugin, "the error panel appears with its actions", bool(hit) and bool(buttons), {"match": hit.group(0) if hit else None, "buttons": buttons[:6]})
    if plugin == "navide.mini-ide": rec(cap, plugin, "open a file in Mini-IDE to raise the panel", "MANUAL", "Mini-IDE has no MCP open action; open a file once while the entry is broken")

# ---- C1 section 3: process lifetime ----
def phase_lifetime():
    cap = {"windows": "C1", "linux": "C5", "macos": "C5-mac"}[PLAT]; pid = PROBE_IDS["probe-sandbox"]
    if gate(cap, "probe-sandbox", ["disabling the plugin ends every backend process"]): return
    run_probe("probe-sandbox", [{"label": "env", "kind": "native", "op": "env"}])
    before = backend_pids(pid) + (backend_pids("navide-sandbox.exe") if WIN else [])
    d = ext("plugins_disable", {"namespace": "vmprobe", "name": "probe-sandbox"}); time.sleep(6)
    after = [p for p in backend_pids(pid)] + ([p for p in backend_pids("navide-sandbox.exe")] if WIN else [])
    verdict(cap, "probe-sandbox", "disabling the plugin ends every backend process", bool(before) and not after, {"before": before[:6], "after": after[:6], "disable": json.dumps(d)[:200]})
    rec(cap, "probe-sandbox", "quit Navide / End task leaves no backend process", "MANUAL", "C1 doc section 3 steps 2-3; run host/restart-app.sh and list again")
    e = ext("plugins_enable", {"namespace": "vmprobe", "name": "probe-sandbox"})
    if not e.get("ok"): print("re-enable is the user's: press Enable in Settings for", pid, json.dumps(e)[:200])

def phase_stop():
    p = ROOT / "fakesvc.pid"
    if p.exists():
        pid = int(p.read_text().strip())
        try: os.kill(pid, signal.SIGTERM)
        except OSError as e: print("fakesvc", pid, e)
        p.unlink()

PH = {"setup": phase_setup, "sandbox": phase_sandbox, "network": phase_network, "channel": phase_channel, "crash": phase_crash, "crashcpu": phase_crashcpu, "watchdog": phase_watchdog,
      "gitcreds": phase_gitcreds, "share": phase_share, "keys": phase_keys, "browserport": phase_browserport, "aidispatch": phase_aidispatch, "regress": phase_regress,
      "p1": phase_p1, "lifetime": phase_lifetime, "stop": phase_stop,
      "errpanel-break": lambda: phase_errpanel("break"), "errpanel-check": lambda: phase_errpanel("check"), "errpanel-restore": lambda: phase_errpanel("restore"),
      "install": lambda: [install(n) for n in (PROBE_IDS if arg in ("", "all") else [arg])]}
try:
    PH[phase]()
except Exception as e:
    import traceback; traceback.print_exc(); rec("driver", "-", "driver error in " + phase, "FAIL", "", repr(e))
save(); print("phase", phase, "fails", fails, flush=True); sys.exit(1 if fails else 0)
