# acct.py <root> <phase>: claude account checks for the 0.2.51 final candidate (stub CLI, fake OAuth logins built at
# run time, never printed). Workspace wm with pane m1 comes from macsmoke.py.
#   seed      (on released 0.2.50) Default = vm-a, create VM-B and make it active (live login = vm-b),
#             create VM-C with a dead slot copy
#   migrate   (first RC start) backend.log migration lines, marker, backups, homeOwners, per-account logins
#   switch    b: m1 B -> Default -> B through cli_profiles.set_default force+unattended: name kept, --resume, restart
#   refuse    e1: deleting B (owner of ~/.claude, active, m1 on it) is refused
#   interrupt d1: a slow turn on m1, then a forced switch to Default while it runs: badge + toast + switch_interrupted
#   expiredtx d2a: the CLI prints "Login reached its time limit · Please run /login": pane badge
#   failover  c: auto policy, /usage says Default full and B has headroom, CLI prints the session-limit line
#   expiredus d2b: /usage of the current account says the login is dead: re-login notice with its button -> login pane
#   delete    e2: m1 off B, delete B: ownership goes to Default, Default's login in ~/.claude
import base64, json, os, re, secrets, sqlite3, subprocess, sys, time, uuid, pathlib
ROOTP, phase = sys.argv[1:3]; MYPHASE = phase
sys.argv = [sys.argv[0], ROOTP, "wm", "state"]
exec(open(ROOTP + "/lineage.py", encoding="utf-8").read().split('if phase == "setup":')[0])
phase = MYPHASE; PHASE = "acct-" + phase
MAC = sys.platform == "darwin"; HOME = pathlib.Path.home(); PROF = HOME / ".navide/cli-profiles/claude"
AST = ROOT / "acct.json"; ast = json.loads(AST.read_text()) if AST.exists() else {}
def save(): AST.write_text(json.dumps(ast, indent=1))
def now_ms(): return int(time.time() * 1000)
def cred(dead=False):
    t = now_ms()
    return {"claudeAiOauth": {"accessToken": "fake-at-" + secrets.token_hex(12), "refreshToken": "fake-rt-" + secrets.token_hex(12),
            "expiresAt": t + 8 * 3600_000, "refreshTokenExpiresAt": (t - 3600_000) if dead else t + 30 * 86400_000,
            "scopes": ["user:inference", "user:profile"], "subscriptionType": "max"}}
def acct(email, name): return {"emailAddress": email, "accountUuid": str(uuid.uuid4()), "organizationUuid": str(uuid.uuid4()), "displayName": name}
def kc_set(svc, obj):
    r = subprocess.run(["security", "add-generic-password", "-U", "-a", os.environ.get("USER", ""), "-s", svc, "-w", json.dumps(obj, separators=(",", ":"))], capture_output=True, text=True)
    return r.returncode
def kc_has(svc): return subprocess.run(["security", "find-generic-password", "-s", svc], capture_output=True).returncode == 0
def write_live(obj, account):
    if MAC: say("keychain live", kc_set("Claude Code-credentials", obj))
    else: p = HOME / ".claude/.credentials.json"; p.write_text(json.dumps(obj)); say("live file", p)
    cj = HOME / ".claude.json"; d = json.loads(cj.read_text()) if cj.exists() else {}; d["oauthAccount"] = account; cj.write_text(json.dumps(d, indent=1))
def write_slot(pid, obj, account):
    slot = PROF / pid; slot.mkdir(parents=True, exist_ok=True)
    if MAC: say("keychain slot", pid, kc_set(f"Navide CLI account claude-{pid}", obj))
    else: (slot / ".credentials.json").write_text(json.dumps(obj))
    (slot / "oauth-account.json").write_text(json.dumps(account))
def live_email():
    try: return (json.loads((HOME / ".claude.json").read_text()).get("oauthAccount") or {}).get("emailAddress")
    except Exception as e: return f"err {e}"
def profiles_doc():
    db = sqlite3.connect(f"file:{data_dir() / 'navide.db'}?mode=ro", uri=True)
    row = db.execute("select value from kv where key='cli_profiles'").fetchone(); db.close()
    return json.loads(row[0]) if row else {}
def blog(): p = data_dir() / "logs/backend.log"; return p.read_text("utf-8", "replace") if p.exists() else ""
PANE = os.environ.get("PANE", "m1")
def m1(): return next((p["pane_id"] for p in records() if (p.get("custom_name") or p.get("auto_name")) == PANE and p.get("spawn_status") != "removed"), None)
def status(): return external(B(), "cli_get_status", {"target": f"wm/{PANE}", "workspace_path": ws})
def page(): return Cdp(main_page(ws))
def snap(name):
    c = page(); c.call("Page.enable"); (SHOTS / f"{name}.png").write_bytes(base64.b64decode(c.call("Page.captureScreenshot", format="png")["data"])); say("shot", name)
def body(): return page().ev("document.body.innerText") or ""
def argv_lines():
    if WIN: return "(windows: read over ssh)"
    out = subprocess.run(["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True).stdout
    return "\n".join(l.strip()[:240] for l in out.splitlines() if "claude" in l and ("--resume" in l or "--session-id" in l) and "/usage" not in l)
def set_default(pid, unattended=True):
    p = {"agent_key": "claude", "profile_id": pid, "force": True}
    if unattended: p["unattended"] = True
    r = B().call("cli_profiles.set_default", **p); say("set_default", pid, json.dumps(r.get("payload"), ensure_ascii=False)[:300]); return r.get("payload") or {}
def send_m1(text):
    r = external(B(), "cli_send", {"to": f"wm/{PANE}", "text": text, "workspace_path": ws}); say("cli_send", json.dumps(r, ensure_ascii=False)[:160]); return r
def wait_idle(t0, limit=120):
    while time.time() - t0 < limit:
        time.sleep(4); st = status(); la = st.get("last_activity") or {}
        if la.get("type") == "turn_complete" and la.get("age_seconds", 999) < time.time() - t0 and not st.get("busy"): return st
    return None
def wait_for(fn, limit=90, every=3):
    t0 = time.time()
    while time.time() - t0 < limit:
        v = fn()
        if v: return v
        time.sleep(every)
    return None
RULES = ROOT / "stub.log.rules.json"
def rules(lst): RULES.write_text(json.dumps(lst, ensure_ascii=False), encoding="utf-8")
def usage(acct_key, val): (ROOT / f"usage-{acct_key}.txt").write_text(str(val))
def m1_account(): st = status(); return (st.get("account") or {}), st

if phase == "seed":
    say("version", page().ev("window.agentTeam && window.agentTeam.version"))
    write_live(cred(), acct("vm-a@example.invalid", "VM A"))
    b = B(); r = b.call("cli_profiles.create", agent_key="claude", name="VM-B")["payload"]; ast["B"] = r["profile"]["id"]; say("created B", ast["B"])
    r = b.call("cli_profiles.create", agent_key="claude", name="VM-C")["payload"]; ast["C"] = r["profile"]["id"]; say("created C", ast["C"]); save()
    sw = set_default(ast["B"]); time.sleep(5)
    write_live(cred(), acct("vm-b@example.invalid", "VM B"))
    write_slot(ast["C"], cred(dead=True), acct("vm-c@example.invalid", "VM C"))
    doc = profiles_doc(); say("doc defaults", doc.get("defaults"), "profiles", [(p.get("id"), p.get("name")) for p in doc.get("profiles", [])])
    dslot = PROF / "__default__"
    have = {"default slot copy": (kc_has("Navide CLI account claude-__default__") if MAC else (dslot / ".credentials.json").exists()),
            "B active": (doc.get("defaults") or {}).get("claude") == ast["B"], "live email": live_email()}
    say("seeded", have); time.sleep(20)
    rec("seed (0.2.50): Default=vm-a captured into its slot, VM-B active with the live login, VM-C dead slot", have["default slot copy"] and have["B active"] and have["live email"] == "vm-b@example.invalid", json.dumps(have))
elif phase == "migrate":
    say("version", page().ev("window.agentTeam && window.agentTeam.version"))
    L = [l for l in blog().splitlines() if "login migration" in l or "single-login" in l]
    for l in L: say("LOG", l[:300])
    doc = profiles_doc(); owner = (doc.get("homeOwners") or {}).get("claude")
    marker = (PROF / ".single-login-migrated").exists(); bk = PROF / ".login-backups"
    backups = sorted(p.name for p in bk.iterdir()) if bk.exists() else []
    def acted(slot): return next((re.search(r"login migration: \S+ (\S+)", l).group(1) for l in L if re.search(rf"login migration: {re.escape(slot)} ", l)), None)
    res = {"owner": owner, "marker": marker, "backups": backups, "B": acted(ast["B"]), "__default__": acted("__default__"), "C": acted(ast["C"]),
           "live email": live_email(), "default config-dir login": (PROF / "__default__/config-dir/.credentials.json").exists() if not MAC else "keychain(hashed)",
           "failed": any("migration failed" in l for l in L)}
    say("migration", res); ast["migration"] = res; save()
    rec("a: startup migration ran and logged one line per account", len([l for l in L if "login migration: " in l and "(removed" in l]) >= 3 and marker and not res["failed"], json.dumps(L, ensure_ascii=False)[:850])
    rec("a: the active account (VM-B) owns ~/.claude and is kept", owner == ast["B"] and res["B"] == "kept" and res["live email"] == "vm-b@example.invalid", json.dumps(res, ensure_ascii=False))
    rec("a: Default's captured login promoted into its own config dir", res["__default__"] == "promoted", json.dumps(res, ensure_ascii=False))
    rec("a: VM-C (dead login) reported needs-login", res["C"] == "needs-login", json.dumps(res, ensure_ascii=False))
    rec("a: removed copies backed up locally (names only)", len(backups) >= 1, json.dumps(backups))
    t = body(); hit = [s for s in ("has expired. Sign in again", "需要重新登入") if s in t]; snap("acct-a-after-migration")
    rec("a: needs-login account shows the sign-in-again notice", bool(hit), f"VM-C notice in window: {hit}")
elif phase == "switch":
    p0 = m1(); a0, st0 = m1_account(); say("m1", p0, a0)
    n = secrets.token_hex(3); t0 = time.time(); send_m1(f"before-switch-{n} please reply"); wait_idle(t0)
    out = {}
    for target, label in ((None, "Default"), (ast["B"], "VM-B")):
        t1 = time.time(); sw = set_default(target)
        acc = wait_for(lambda: (lambda a: a if (a.get("profile_id") or a.get("profileId") or "__default__") == (target or "__default__") or a.get("slot") == (target or "__default__") else None)(m1_account()[0]), 90)
        time.sleep(8); p1 = m1(); st = status(); lg = external(B(), "cli_read_log", {"target": "wm/m1", "workspace_path": ws, "lines": 200})
        out[label] = {"switch": {k: sw.get(k) for k in ("ok", "needsLogin", "restarted", "queued") if k in sw}, "account": st.get("account"), "pane_id": p1, "same_id": p1 == p0,
                      "name_kept": p1 is not None, "argv": argv_lines()[-600:], "scrollback_marker": f"before-switch-{n}" in json.dumps(lg, ensure_ascii=False), "took_s": round(time.time() - t1, 1)}
        say(label, json.dumps(out[label], ensure_ascii=False)[:900]); snap(f"acct-b-on-{label}")
        rec(f"b: manual switch to {label}: m1 restarts on that account, name kept, conversation resumed",
            p1 is not None and bool(acc) and (WIN or "--resume" in out[label]["argv"]) and out[label]["scrollback_marker"], json.dumps(out[label], ensure_ascii=False)[:850])
    L = [l[:260] for l in blog().splitlines() if "account switch" in l][-6:]; say("LOG", L)
    sl = B().call("account_switch_log.list", limit=5).get("payload"); say("switch log", json.dumps(sl, ensure_ascii=False)[:600])
    rec("b: account_switch_log records the switches", bool((sl or {}).get("entries")), json.dumps(sl, ensure_ascii=False)[:500])
elif phase == "refuse":
    r = B().call("cli_profiles.delete", id=ast["B"]); say("delete B", json.dumps(r, ensure_ascii=False)[:400])
    pl = r.get("payload") or {}; txt = json.dumps(r, ensure_ascii=False)
    doc = profiles_doc()
    rec("e1: deleting VM-B (owner of ~/.claude, active, m1 on it) is refused", any(k in txt for k in ("PROFILE_ACTIVE", "HOME_LOGIN_IN_USE", "ACCOUNT_DIR_IN_USE")) and any(p.get("id") == ast["B"] for p in doc.get("profiles", [])), txt[:500])
elif phase == "interrupt":
    n = secrets.token_hex(3); rules([{"match": f"slow-{n}", "text": f"slow done {n}", "sleep": 60}])
    t0 = time.time(); send_m1(f"slow-{n} take your time")
    busy = wait_for(lambda: status().get("busy"), 40, 2); say("busy", busy); time.sleep(6)
    sw = set_default(None, unattended=False)
    hit = wait_for(lambda: (lambda t: [s for s in ("Switch interrupted", "切換中斷") if s in t] or None)(body()), 90, 3)
    t = body(); toast = [s for s in ("interrupted the turn", "正在進行的那一輪被中斷") if s in t]
    badge = page().ev("(()=>{const e=document.querySelector('.switch-interrupted-inline'); return e?e.innerText.trim():null})()")
    snap("acct-d1-switch-interrupted"); RULES.unlink(missing_ok=True)
    L = [l[:260] for l in blog().splitlines() if "switch_interrupted" in l or "interrupted" in l.lower()][-5:]
    rec("d1: forced switch during a running turn marks the pane 'Switch interrupted'", bool(badge) or bool(hit), f"badge={badge} hits={hit}")
    rec("d1: the switch-interrupted toast shows", bool(toast), f"toast={toast} log={L}")
elif phase == "expiredtx":
    n = secrets.token_hex(3); rules([{"match": f"exp-{n}", "text": "Login reached its time limit · Please run /login"}])
    t0 = time.time(); send_m1(f"exp-{n} hello"); wait_idle(t0, 90)
    badge = wait_for(lambda: page().ev("(()=>{const e=document.querySelector('.login-expired-inline'); return e?e.innerText.trim():null})()"), 40, 3)
    snap("acct-d2a-login-expired-badge"); RULES.unlink(missing_ok=True)
    rec("d2a: 'Login reached its time limit · Please run /login' in the pane shows the Login expired badge", bool(badge), f"badge={badge}")
elif phase == "failover":
    a0, _ = m1_account(); say("m1 account", a0)
    r = B().call("quota_failover.set_policy", mode="auto"); say("policy", json.dumps(r.get("payload"), ensure_ascii=False)[:300])
    full = os.environ.get("FULL", "__default__"); free = "home" if full == "__default__" else "__default__"; usage(full, 100); usage(free, 8); say("usage full", full, "free", free)
    B().call("usage.refresh"); time.sleep(40)
    n = secrets.token_hex(3); rules([{"match": f"lim-{n}", "text": "You've hit your session limit · resets 4:30am (Asia/Taipei)"}])
    t0 = time.time(); send_m1(f"lim-{n} go"); wait_idle(t0, 90)
    moved = wait_for(lambda: (lambda a: a if a and a != a0 else None)(m1_account()[0]), 150, 5)
    fs = external(B(), "cli_failover_state", {}); sl = B().call("account_switch_log.list", limit=3).get("payload")
    snap("acct-c-failover"); RULES.unlink(missing_ok=True)
    say("failover state", json.dumps(fs, ensure_ascii=False)[:700]); say("switch log", json.dumps(sl, ensure_ascii=False)[:500])
    rec("c: session-limit line + full /usage moves m1 to the account with headroom (auto policy)", bool(moved), json.dumps({"from": a0, "to": moved, "log": sl}, ensure_ascii=False)[:850])
    B().call("quota_failover.set_policy", mode="notify"); usage("__default__", 8)
elif phase == "expiredus":
    a0, _ = m1_account(); key = "home" if (ast.get("owner_now") or ast["B"]) == (a0.get("profile_id") or a0.get("profileId")) else "__default__"
    for k in ("home", "__default__"): usage(k, "dead")
    B().call("usage.refresh"); hit = wait_for(lambda: (lambda t: [s for s in ("has expired. Sign in again", "需要重新登入") if s in t] or None)(body()), 150, 5)
    snap("acct-d2b-relogin-notice")
    n0 = len([p for p in records() if p.get("spawn_status") != "removed"])
    clicked = page().ev("(()=>{const b=[...document.querySelectorAll('button')].find(b=>/^(Sign in again|重新登入)$/.test(b.innerText.trim())); if(!b) return null; b.click(); return b.innerText.trim()})()")
    time.sleep(12); n1 = len([p for p in records() if p.get("spawn_status") != "removed"]); snap("acct-d2b-after-click")
    L = [l[:260] for l in blog().splitlines() if "/usage" in l][-4:]
    rec("d2b: /usage reporting a dead login raises the re-login notice", bool(hit), f"hits={hit} log={L}")
    rec("d2b: the notice's Sign in again button opens a sign-in pane", bool(clicked) and n1 > n0, f"clicked={clicked} panes {n0}->{n1}")
    for k in ("home", "__default__"): usage(k, 8)
elif phase == "delete":
    set_default(None); time.sleep(20)
    a, _ = m1_account(); say("m1 account", a)
    r = B().call("cli_profiles.delete", id=ast["B"]); say("delete B", json.dumps(r, ensure_ascii=False)[:400]); time.sleep(5)
    doc = profiles_doc(); owner = (doc.get("homeOwners") or {}).get("claude") or "__default__"
    gone = not any(p.get("id") == ast["B"] for p in doc.get("profiles", [])); bk = PROF / ".login-backups"
    res = {"resp_ok": (r.get("payload") or {}).get("ok", "error" not in json.dumps(r)), "gone": gone, "owner": owner, "live email": live_email(),
           "backups": sorted(p.name for p in bk.iterdir()) if bk.exists() else []}
    say("after delete", res); snap("acct-e2-after-delete")
    rec("e2: deleting the ~/.claude owner hands ownership to Default and moves Default's login into ~/.claude", gone and owner == "__default__" and res["live email"] == "vm-a@example.invalid", json.dumps(res, ensure_ascii=False)[:800])
    st = status(); rec("e2: m1 still alive afterwards", bool(st.get("ok")), json.dumps(st.get("account"), ensure_ascii=False))
elif phase == "paneswitch":
    p0 = m1(); url = pane_url(p0)
    if not url:  # the pane's MCP file can still carry an older pane id: take the one file that is not another pane's
        files = sorted((data_dir() / "plan-mcp-panes").glob("*.json"), key=lambda p: -p.stat().st_mtime)
        url = json.loads(files[0].read_text())["mcpServers"]["navide"]["url"] if files else None
    say("m1", p0, "url", bool(url))
    n = secrets.token_hex(3); t0 = time.time(); send_m1(f"before-paneswitch-{n} please reply"); wait_idle(t0, 60)
    seq = ((ast["B"], "VM-B"), ("__default__", "Default")) if not os.environ.get("ONLY_DEFAULT") else (("__default__", "Default"),)
    for target, label in seq:
        p0 = m1(); url = pane_url(p0) or url; before = argv_lines(); t1 = time.time()
        r = mcp(url, "cli_account_switch", {"agent": "claude", "profile_id": target, "reason": "VM retest: manual switch of m1", "pane_id": p0})
        say("cli_account_switch", label, json.dumps(r, ensure_ascii=False)[:500])
        acc = wait_for(lambda: (lambda a: a if a.get("profile_id") == target else None)(m1_account()[0]), 90)
        time.sleep(8); after = argv_lines(); p1 = m1(); lg = external(B(), "cli_read_log", {"target": "wm/m1", "workspace_path": ws, "lines": 300})
        res = {"resp": r, "account": m1_account()[0], "name_kept": p1 is not None, "pane_id_same": p1 == p0, "restarted": before != after,
               "resume": "--resume" in after, "marker_in_log": f"before-paneswitch-{n}" in json.dumps(lg, ensure_ascii=False), "took_s": round(time.time() - t1, 1), "argv_after": after[-400:]}
        say(label, json.dumps(res, ensure_ascii=False)[:900]); snap(f"acct-b-pane-{label}")
        rec(f"b: cli_account_switch m1 -> {label}: restarts on that account, name kept, --resume, conversation kept",
            bool(acc) and res["name_kept"] and (WIN or (res["restarted"] and res["resume"])) and res["marker_in_log"], json.dumps(res, ensure_ascii=False)[:850])
    L = [l[:260] for l in blog().splitlines() if "account switch" in l][-6:]; say("LOG", L)
    sl = B().call("account_switch_log.list", limit=5).get("payload"); say("switch log", json.dumps(sl, ensure_ascii=False)[:600])
    rec("b: backend.log / account_switch_log record the switch", bool(L) or bool((sl or {}).get("entries")), json.dumps({"log": L, "db": sl}, ensure_ascii=False)[:600])
elif phase == "interrupt2":
    r = external(B(), "cli_open_agent", {"agent": "claude", "name": "m2", "task": "reply ready", "workspace_path": ws}); say("open m2", json.dumps(r, ensure_ascii=False)[:300])
    st2 = lambda: external(B(), "cli_get_status", {"target": "wm/m2", "workspace_path": ws})
    wait_for(lambda: st2().get("ok") and not st2().get("busy"), 90, 4); time.sleep(5); say("m2", json.dumps(st2().get("account"), ensure_ascii=False))
    doc = profiles_doc(); cur = (doc.get("defaults") or {}).get("claude"); target = None if cur else ast["B"]
    n = secrets.token_hex(3); rules([{"match": f"slow2-{n}", "text": f"slow done {n}", "sleep": 70}])
    external(B(), "cli_send", {"to": "wm/m2", "text": f"slow2-{n} take your time", "workspace_path": ws})
    busy = wait_for(lambda: st2().get("busy"), 40, 2); say("m2 busy", busy); time.sleep(6)
    sw = set_default(target, unattended=False)
    hit = wait_for(lambda: (lambda t: [s for s in ("Switch interrupted", "切換中斷") if s in t] or None)(body()), 90, 3)
    t = body(); toast = [s for s in ("interrupted the turn", "正在進行的那一輪被中斷") if s in t]
    badge = page().ev("(()=>{const e=document.querySelector('.switch-interrupted-inline'); return e?e.innerText.trim():null})()")
    snap("acct-d1-m2-switch-interrupted"); RULES.unlink(missing_ok=True)
    say("m2 after", json.dumps(st2().get("account"), ensure_ascii=False))
    rec("d1: forced switch during m2's running turn marks it 'Switch interrupted'", bool(badge) or bool(hit), f"badge={badge} hits={hit} target={target}")
    rec("d1: the switch-interrupted toast shows", bool(toast), f"toast={toast}")

elif phase == "uiswitch":
    # d1 through the clicks a person makes: m2 (following) busy on a slow turn, hover its usage badge, pick the other
    # account, confirm "Switch & Restart".
    st2 = lambda: external(B(), "cli_get_status", {"target": "wm/m2", "workspace_path": ws})
    p2 = next((p["pane_id"] for p in records() if (p.get("custom_name") or p.get("auto_name")) == "m2" and p.get("spawn_status") != "removed"), None)
    doc = profiles_doc(); cur = (doc.get("defaults") or {}).get("claude"); want = "vm-b@" if not cur else "vm-a@"
    n = secrets.token_hex(3); rules([{"match": f"slow3-{n}", "text": f"slow done {n}", "sleep": 75}])
    external(B(), "cli_send", {"to": "wm/m2", "text": f"slow3-{n} take your time", "workspace_path": ws})
    busy = wait_for(lambda: st2().get("busy"), 40, 2); say("m2", p2, "busy", busy, "switch to", want); time.sleep(5)
    c = page()
    js = """(async()=>{const sl=ms=>new Promise(f=>setTimeout(f,ms));
      const host=document.querySelector('.xterm-host[data-pane-id="%s"]'); let el=host; while(el&&!el.querySelector('.usage-badge')) el=el.parentElement;
      const bd=el&&el.querySelector('.pane-header .usage-badge, .usage-badge'); if(!bd) return 'no-badge';
      bd.dispatchEvent(new MouseEvent('mouseenter',{bubbles:true})); await sl(700);
      const pop=document.querySelector('body > .usage-pop'); if(!pop) return 'no-popover';
      const rows=[...pop.querySelectorAll('.usage-acct-row button.usage-acct')]; const names=rows.map(r=>(r.querySelector('.usage-acct-name')||r).innerText.trim());
      const i=names.findIndex(t=>t.startsWith('%s')); if(i<0) return 'no-row '+JSON.stringify(names);
      rows[i].click(); await sl(2500);
      for(let k=0;k<2;k++){const b=[...document.querySelectorAll('.modal .card button.primary, .modal button.primary')][0]; if(!b) break; const t=b.innerText.trim(); b.click(); await sl(2000); if(/Restart|重新啟動|重啟/.test(t)) return 'confirmed '+t;}
      return 'clicked row, no restart confirm; rows='+JSON.stringify(names);})()""" % (p2, want)
    say("ui", c.ev(js))
    hit = wait_for(lambda: (lambda t: [s for s in ("Switch interrupted", "切換中斷") if s in t] or None)(body()), 90, 3)
    t = body(); toast = [s for s in ("interrupted the turn", "正在進行的那一輪被中斷") if s in t]
    badge = page().ev("(()=>{const e=document.querySelector('.switch-interrupted-inline'); return e?e.innerText.trim():null})()")
    snap("acct-d1-ui-switch-interrupted"); RULES.unlink(missing_ok=True)
    L = [l[:240] for l in blog().splitlines() if "switch_interrupted" in l or "switch interrupted" in l.lower()][-3:]
    say("m2 after", json.dumps(st2().get("account"), ensure_ascii=False), L)
    rec("d1 (UI clicks): Switch & Restart during m2's running turn marks it 'Switch interrupted'", bool(badge) or bool(hit), f"badge={badge} hits={hit}")
    rec("d1 (UI clicks): the switch-interrupted toast shows", bool(toast), f"toast={toast} log={L}")

elif phase == "settingsswitch":
    st2 = lambda: external(B(), "cli_get_status", {"target": "wm/m2", "workspace_path": ws})
    if not st2().get("ok"):
        r = external(B(), "cli_open_agent", {"agent": "claude", "name": "m2", "task": "reply ready", "workspace_path": ws}); say("open m2", json.dumps(r, ensure_ascii=False)[:300])
        wait_for(lambda: st2().get("ok") and not st2().get("busy"), 90, 4); time.sleep(5)
    say("m2 before", json.dumps(st2().get("account"), ensure_ascii=False))
    doc = profiles_doc(); cur = (doc.get("defaults") or {}).get("claude"); want = ast["B"] if not cur else "__default__"
    n = secrets.token_hex(3); rules([{"match": f"slow4-{n}", "text": f"slow done {n}", "sleep": 75}])
    external(B(), "cli_send", {"to": "wm/m2", "text": f"slow4-{n} take your time", "workspace_path": ws})
    busy = wait_for(lambda: st2().get("busy"), 40, 2); say("m2 busy", busy, "want", want); time.sleep(5)
    c = page()
    js = r"""(async()=>{const sl=ms=>new Promise(f=>setTimeout(f,ms)); const out=[];
      let s=[...document.querySelectorAll('[title]')].find(e=>/^(Settings|設定)/.test(e.getAttribute('title'))); if(!s) return 'no-settings'; s.click(); await sl(1500);
      const nav=[...document.querySelectorAll('.settings-nav-item, .settings-nav-subitem, [class*=settings-nav] button, [class*=settings-nav] a')];
      const a=nav.find(e=>/^(Accounts|帳號)/i.test((e.innerText||'').trim())); if(!a) return 'no-accounts-nav '+JSON.stringify(nav.map(e=>e.innerText.trim()).slice(0,30)); a.click(); await sl(2000);
      const cards=[...document.querySelectorAll('.cli-card')]; out.push('cards '+cards.length);
      const card=cards.find(c=>(c.innerText||'').includes('%s')); if(!card) return out.concat(['no-card', cards.map(c=>c.innerText.slice(0,60))]).join(' | ');
      const btn=[...card.querySelectorAll('button')].find(b=>/Switch to This Account|切換到這個帳號|切換至此帳號|Set as default|設為預設/.test(b.innerText)); if(!btn) return out.concat(['no-btn', cards.slice(0,4).map(c=>c.innerText.slice(0,50).replace(/\\n/g,' ')+' => '+[...c.querySelectorAll('button')].map(b=>b.innerText.trim()).join(','))]).join(' | ');
      out.push('click '+btn.innerText.trim()); btn.click(); await sl(2500);
      for(let k=0;k<3;k++){const b=[...document.querySelectorAll('.modal .card button.primary, .modal button.primary')][0]; if(!b) break; out.push('confirm '+b.innerText.trim()); b.click(); await sl(2500);}
      return out.join(' | ')})()""" % os.environ.get("CARD", "vm-a@example.invalid")
    say("ui", c.ev(js))
    hit = wait_for(lambda: (lambda t: [s for s in ("Switch interrupted", "切換中斷") if s in t] or None)(body()), 90, 3)
    t = body(); toast = [s for s in ("interrupted the turn", "正在進行的那一輪被中斷") if s in t]
    badge = page().ev("(()=>{const e=document.querySelector('.switch-interrupted-inline'); return e?e.innerText.trim():null})()")
    snap("acct-d1-settings-switch"); RULES.unlink(missing_ok=True); page().ev(JS_CLOSE) if "JS_CLOSE" in globals() else None
    say("m2 after", json.dumps(st2().get("account"), ensure_ascii=False))
    rec("d1 (Settings → Accounts, Switch & Restart) during m2's running turn: 'Switch interrupted' badge", bool(badge) or bool(hit), f"badge={badge} hits={hit}")
    rec("d1 (Settings → Accounts): switch-interrupted toast", bool(toast), f"toast={toast}")
elif phase == "delete2":
    set_default(None); time.sleep(15)
    names = [(p.get("custom_name") or p.get("auto_name")) for p in records() if p.get("spawn_status") != "removed" and p.get("agent") == "claude"]
    for nm in names:
        r = external(B(), "cli_close_agent", {"target": f"wm/{nm}", "workspace_path": ws}); say("close", nm, json.dumps(r, ensure_ascii=False)[:160])
    time.sleep(10)
    r = B().call("cli_profiles.delete", id=ast["B"]); say("delete B", json.dumps(r, ensure_ascii=False)[:400]); time.sleep(5)
    doc = profiles_doc(); owner = (doc.get("homeOwners") or {}).get("claude") or "__default__"
    gone = not any(p.get("id") == ast["B"] for p in doc.get("profiles", [])); bk = PROF / ".login-backups"
    res = {"closed": names, "ok": r.get("ok"), "error": r.get("error"), "gone": gone, "owner": owner, "live email": live_email(),
           "backups": sorted(p.name for p in bk.iterdir()) if bk.exists() else []}
    say("after delete", res); snap("acct-e2-after-delete2")
    rec("e2: with no pane on it, deleting the ~/.claude owner (VM-B) hands ownership to Default and moves Default's login into ~/.claude", gone and owner == "__default__" and res["live email"] == "vm-a@example.invalid", json.dumps(res, ensure_ascii=False)[:800])
elif phase == "smoke":
    v = page().ev("window.agentTeam && window.agentTeam.version"); say("version", v)
    n = "s" + secrets.token_hex(2); t0 = time.time()
    r = external(B(), "cli_open_agent", {"agent": "claude", "name": n, "task": "reply ready", "workspace_path": ws}); say("open", json.dumps(r, ensure_ascii=False)[:200])
    L0 = (ROOT / "stub.log").stat().st_size
    st = wait_for(lambda: (lambda s: s if (s.get("last_activity") or {}).get("type") == "turn_complete" else None)(external(B(), "cli_get_status", {"target": f"wm/{n}", "workspace_path": ws})), 90, 4)
    grew = (ROOT / "stub.log").stat().st_size > L0; snap("smoke-claude-pane")
    rec("smoke (RC after upgrade): claude pane opens, kickoff sent, stub answered, turn completes", bool(r.get("ok")) and r.get("kickoff") == "sent" and grew and bool(st), json.dumps({"open": r, "turn_s": round(time.time() - t0, 1), "account": (st or {}).get("account")}, ensure_ascii=False)[:600])
    wd = [l[:200] for l in blog().splitlines() if "loop_watchdog" in l]
    rec("smoke: backend.log has no loop_watchdog", not wd, json.dumps(wd[:3]))
    h = page().ev("JSON.stringify({wn:!!document.querySelector('[data-testid*=whats-new], .whats-new, [class*=whats-new]'), title: document.title})"); say("whats new now", h)
elif phase == "pin":
    a, st = m1_account(); doc = profiles_doc(); say("m1 account", a, "paneDefaults", json.dumps(doc.get("paneDefaults"), ensure_ascii=False)[:300])
    active = (doc.get("defaults") or {}).get("claude") or "__default__"
    rec("restore pin: after the upgrade restart m1 follows the active account (not pinned to Default)", a.get("profile_id") == active and not (a.get("pin") and a.get("profile_id") == "__default__" and active != "__default__"),
        json.dumps({"m1": a, "active": active, "paneDefaults": doc.get("paneDefaults")}, ensure_ascii=False)[:600])
elif phase == "fromcheck":
    sl = (B().call("account_switch_log.list", limit=10).get("payload") or {}).get("entries") or []
    rows = [{k: e.get(k) for k in ("id", "pane_name", "from_profile_id", "from_name", "to_profile_id", "to_name", "status", "source")} for e in sl]
    for r in rows: say("switch", json.dumps(r, ensure_ascii=False))
    ok_rows = [r for r in rows if str(r["status"]).startswith("switched")]
    bad = [r for r in ok_rows if not r["from_profile_id"] or r["from_profile_id"] == r["to_profile_id"]]
    rec("from field: every completed switch records the account it left (from != to, not empty)", bool(ok_rows) and not bad, json.dumps({"rows": rows[:6], "bad": bad}, ensure_ascii=False)[:850])
elif phase == "notice":
    B().call("usage.refresh"); t0 = time.time()
    hit = wait_for(lambda: (lambda t: [s for s in ("has expired. Sign in again", "需要重新登入", "Sign in again") if s in t] or None)(body()), 120, 5)
    snap("acct-notice"); say("notice", hit, round(time.time() - t0, 1))
    rec("a: VM-C (expired) shows the sign-in-again notice in the window", bool(hit), f"hits={hit} after {round(time.time()-t0,1)}s")
elif phase == "openm2":
    r = external(B(), "cli_open_agent", {"agent": "claude", "name": "m2", "task": "reply ready", "workspace_path": ws}); say("open m2", json.dumps(r, ensure_ascii=False)[:300])
    wait_for(lambda: status().get("ok") and not status().get("busy"), 90, 4); time.sleep(5); say("m2", json.dumps(status().get("account"), ensure_ascii=False))
elif phase == "apikey":
    lg = json.dumps(external(B(), "cli_read_log", {"target": f"wm/{PANE}", "workspace_path": ws, "lines": 80}), ensure_ascii=False)
    stuck = any(s in lg for s in ("use this API key", "Do you want to use this API key"))
    a, st = m1_account(); snap("acct-apikey-default-pane")
    rec(f"API key: {PANE} on {a.get('profile_id')} is not stuck at the 'use this API key' prompt", not stuck and bool(st.get("ok")), json.dumps({"stuck": stuck, "account": a, "last": (st.get("last_activity") or {})}, ensure_ascii=False)[:500])
elif phase == "convcheck":
    a, st = m1_account(); sl = (ROOT / "stub.log"); before = re.findall(r"before-paneswitch-[0-9a-f]+", sl.read_text("utf-8", "replace"))
    n = secrets.token_hex(3); size0 = sl.stat().st_size; t0 = time.time(); send_m1(f"after-default-{n} please reply"); wait_idle(t0, 90); time.sleep(3)
    new = sl.read_text("utf-8", "replace")[size0:] if sl.stat().st_size >= size0 else sl.read_text("utf-8", "replace")
    req_has_after = f"after-default-{n}" in new; req_has_before = bool(before) and before[-1] in new
    say("convcheck", json.dumps({"account": a, "before_marker": before[-1:] , "new_bytes": len(new), "after_in_req": req_has_after, "before_in_same_req": req_has_before}, ensure_ascii=False))
    rec("b: after switching back to Default, m1 answers on Default and the request carries the pre-switch conversation",
        a.get("profile_id") == "__default__" and req_has_after and req_has_before, json.dumps({"account": a, "after_in_req": req_has_after, "before_in_same_req": req_has_before}, ensure_ascii=False))
