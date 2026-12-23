# drill.py <root> <phase>: the 0.2.59 continuity drill. Every pane must be working again within 5 minutes of a
# disruption. Runs in a throwaway macOS clone after host/macos-drill.sh installed the app (macos-up.sh). Nothing talks
# to a real account or API: the panes run the real Claude Code through drillclaude.sh, which pins ANTHROPIC_BASE_URL to
# stub.py and answers `claude -p /usage` from usage-<slot>.txt; the logins are fake-at-/fake-rt- strings made at run
# time (acct.py's cred()), written only into this guest's keychain, never printed.
#   firstrun : S7, after macos-up: the first-launch wizard and the first usable pane, step by step, joined with the
#              host's install timings (firstrun-host.json). Only measures; changes nothing in the app.
#   setup    : install drillclaude.sh as `claude`, fake logins for Default / VM-B / VM-C, open d1..d4 in workspace wm
#   s1 .. s9 : one scenario each (below); `all` = setup, s9, s1..s6, s8. s9 goes first: it is the longest, and a round cut
#              short must have it. s1 before the manual switches (an automatic switch blocks the next one for 10 min),
#              manual switches >= 60 s apart.
#              A comma list (setup,s1,s3a,s3b) runs just those, in that order.
#     s1 quota     every pane's CLI prints the session-limit line; Default's /usage says full, VM-B has room
#                  (auto policy) -> each pane on VM-B and working
#     s2 switch    cli_profiles.set_default VM-C (force, unattended) while d1, d2 are mid-turn
#     s3a restart  quit the app over CDP (Browser.close, the app's own quit path) the moment d1's turn reaches the
#                  stub (the message was just taken in), start it again with `open -a`
#     s3b restart  the same, 7 s into d1's turn (mid-turn)
#     s4 network   default-route interface down and the stub stopped (SIGSTOP on the recorded stub.pid) for 90 s,
#                  messages sent meanwhile; timed from the moment the network is back
#     s5 crash     kill -9 each pane's CLI, by the pid drillclaude.sh recorded for it
#     s6 default   cli_profiles.set_default back to Default (the original login)
#     s8 waiting   d1 parks on an AskUserQuestion menu while d2..d4 hit the limit: they must move and come back; once
#                  d1 is answered it must move to the same account and come back (timed from the answer). Runs last:
#                  it waits out the 10 min between automatic switches.
#     s9 hung      panes of its own, h1..h5, about 30 min: h1's CLI is frozen mid-turn (SIGSTOP on its recorded pid) and
#                  must be marked as stuck, reopened on the same conversation and account, and answer; h2 (finished),
#                  h3 (a command that prints nothing) and h4 (waiting on a menu) must be neither marked nor reopened.
#                  h5's CLI is frozen too, but a command still runs below it: it must not be reopened, and it must finish
#                  its turn once the command ends
# "Back" = the stub received a request from the pane (its DRILL-<name> token) after the disruption, or a turn of the
# pane ended after it (a held-up turn that got its answer); a pane that has
# not come back by itself after AUTO_WAIT s gets one probe message through cli_send. Rows go to drill.jsonl
# (host/drill-scorecard.py turns them into the report card) and results.jsonl (rec()).
import base64, hashlib, json, os, pathlib, re, secrets, shutil, signal, subprocess, sys, time, unicodedata, urllib.request, uuid
ROOTP, MYPHASE = sys.argv[1:3]
sys.argv = [sys.argv[0], ROOTP, "wm", "state"]
exec(open(ROOTP + "/lineage.py", encoding="utf-8").read().split('if phase == "setup":')[0])
phase = MYPHASE; PHASE = "drill-" + phase
sys.path.insert(0, ROOTP); import drill_verdicts as DV
HOME = pathlib.Path.home(); PROF = HOME / ".navide/cli-profiles/claude"
NAMES = [f"d{i}" for i in range(1, int(os.environ.get("DRILL_PANES", "4")) + 1)]
AUTO_WAIT = int(os.environ.get("DRILL_AUTO_WAIT", "90")); LIMIT = DV.LIMIT_S
SF = ROOT / "drill.json"; dst = json.loads(SF.read_text()) if SF.exists() else {}
def save(): SF.write_text(json.dumps(dst, indent=1))
STUB = ROOT / "stub.log"; RULES = ROOT / "stub.log.rules.json"; CLIPIDS = ROOT / "clipids.jsonl"
LIMIT_LINE = "You've hit your session limit · resets 4:30am (Asia/Taipei)"
TITLES = {"s1": "額度用完自動換號", "s1a": "啟動 3 分鐘內額度用完", "s1u": "啟動 3 分鐘內用完、用量讀不到", "s1o": "啟動 3 分鐘內用完、用量仍回舊數字", "s2": "手動換帳號", "s3a": "重開 App（訊息剛送進分格）", "s3b": "重開 App（回合中途）", "s4": "API 沒有回應 90 秒", "s5": "CLI 程序當掉",
          "s6": "原始登入（Default）切換", "s8": "換號時有 1 格停在等確認", "s9": "卡死的格自動重開、其他安靜的格不動", "s10": "換回正常帳號後，不會被舊的登入過期文字誤報", "S7": "新使用者首次安裝到第一個能用的分格"}

def tok(n): return f"DRILL-{n}"
def ext(tool, args):
    try: return external(B(), tool, args)
    except Exception as e: return {"ok": False, "error": f"{type(e).__name__}: {e}"}
def status(n): return ext("cli_get_status", {"target": f"wm/{n}", "workspace_path": ws})
def send(n, text): r = ext("cli_send", {"to": f"wm/{n}", "text": text, "workspace_path": ws}); say("send", n, json.dumps(r, ensure_ascii=False)[:160]); return r
def rules(lst): RULES.write_text(json.dumps(lst, ensure_ascii=False), encoding="utf-8")
def usage(slot, session, week): (ROOT / f"usage-{slot}.txt").write_text(f"{session} {week}\n")
def stub_off(): return STUB.stat().st_size if STUB.exists() else 0
LIMITED = ROOT / "stub.log.limited.json"
def out_of_quota(pane, off=0):
    """From now on the stub refuses, with a real HTTP 429, every request of the login this pane last used. The CLI then prints
    its own limit text, ends the turn with an error and fires StopFailure; the plain-text rule did none of that."""
    fp = None
    for l in STUB.read_text(encoding="utf-8", errors="replace").splitlines():
        try: d = json.loads(l)
        except ValueError: continue
        if d.get("auth") and tok(pane) in json.dumps(d.get("messages", []), ensure_ascii=False): fp = d["auth"]
    if fp: LIMITED.write_text(json.dumps({"auth": fp, "resets_at": int(time.time()) // 3600 * 3600 + 7200, "type": "five_hour"}))
    say("the spent login", fp); return bool(fp) and fp.startswith("bearer:")
def limit_rows(t0):
    """{pane: [error, HTTP status, window]} of the limit errors the CLI wrote into its conversations since t0."""
    out = {}; since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t0))
    for f in (HOME / ".claude/projects").glob("*/*.jsonl"):
        pane = None
        for l in f.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.search(r"DRILL-([dhm]\d+)", l) if pane is None else None; pane = m.group(1) if m else pane
            if '"isApiErrorMessage":true' not in l: continue
            try: d = json.loads(l)
            except ValueError: continue
            if pane and str(d.get("timestamp", "")) >= since: out.setdefault(pane, []).append([d.get("error"), d.get("apiErrorStatus"), (d.get("quotaLimits") or {}).get("rateLimitType")])
    return out
def stub_reqs(off, answered=False):
    """(arrival time, request text) of every stub request logged after byte offset off; answered: without the refused ones."""
    if not STUB.exists(): return []
    with STUB.open("rb") as f: f.seek(off); raw = f.read().decode("utf-8", "replace")
    out = []
    for l in raw.splitlines():
        try: d = json.loads(l)
        except ValueError: continue
        if answered and d.get("limited"): continue
        out.append((d.get("at", 0), json.dumps(d.get("messages", []), ensure_ascii=False)))
    return out
def last_user(text):
    """The last user text of a logged request (what the rule matching in stub.py looks at)."""
    try: msgs = json.loads(text)
    except ValueError: return text
    u = next((m for m in reversed(msgs) if m.get("role") == "user"), {}); c = u.get("content")
    return json.dumps(c, ensure_ascii=False) if c is not None else ""
def wait_for(fn, limit=90, every=3):
    t0 = time.time()
    while time.time() - t0 < limit:
        v = fn()
        if v: return v
        time.sleep(every)
    return None
def blog_off(): p = data_dir() / "logs/backend.log"; return p.stat().st_size if p.exists() else 0
def blog_since(off):
    p = data_dir() / "logs/backend.log"
    if not p.exists(): return []
    with p.open("rb") as f: f.seek(off); return f.read().decode("utf-8", "replace").splitlines()
def acct_of(st):
    a = st.get("account") or {}
    return a.get("profile_id") or a.get("profileId") or "__default__"
def set_default(pid):
    p = {"agent_key": "claude", "profile_id": pid, "force": True, "unattended": True}
    r = B().call("cli_profiles.set_default", **p); say("set_default", pid, json.dumps(r.get("payload"), ensure_ascii=False)[:300])
    dst["last_switch"] = time.time(); save(); return r.get("payload") or {}
def gap_since_switch(sec=65):
    left = dst.get("last_switch", 0) + sec - time.time()
    if left > 0: say("waiting", round(left), "s: one account switch per 60 s"); time.sleep(left)
def make_busy(names, sec):
    """Give names a turn that lasts sec seconds (the stub holds its answer), so the disruption lands mid-turn."""
    if not names: return
    k = secrets.token_hex(3); rules([{"match": f"work-{k}", "sleep": sec, "text": "work done"}]); off = stub_off()
    for n in names: send(n, f"{tok(n)} work-{k}: keep working on the task")
    wait_for(lambda: all(any(f"work-{k}" in last_user(t) and tok(n) in t for _, t in stub_reqs(off)) for n in names), 60, 2)
    say("busy", names, sec, "s")

MENU_RE = re.compile(r"Stop and wait for limit to reset")
def look(n, t0, seen, was):
    """Note when a pane moves account and when the CLI's out-of-quota menu shows; keep that screen. Nothing is pressed."""
    el = round(time.time() - t0, 1); st = status(n); a = acct_of(st); u = (st.get("ui") or {}).get("status")
    if u != was.get(n + ".ui"): seen.setdefault("status_s", {}).setdefault(n, []).append([el, u]); was[n + ".ui"] = u
    if a != was.get(n): seen.setdefault("moved_s", {}).setdefault(n, el)
    if n in seen.get("menu_s", {}): return
    r = ext("cli_read_log", {"target": f"wm/{n}", "workspace_path": ws, "tail_lines": 40})
    tail = str(r.get("text") or r.get("log") or r.get("lines") or "")
    if MENU_RE.search(tail):
        seen.setdefault("menu_s", {})[n] = el; d = ROOT / "drill-logs"; d.mkdir(exist_ok=True)
        (d / f"limit-menu-{n}-{int(t0)}.txt").write_text(DV.redact(tail), "utf-8")
def watch(t0, after, want=None, limit=LIMIT, auto_wait=AUTO_WAIT, names=None, turns=True, hands_off=(), seen=None, was=None):
    """Observe each pane until it is back or limit s pass. after[n]: only stub requests later than this count."""
    names = names or NAMES; obs = {n: {"pane": n, "back_s": None, "auto_s": None} for n in names}; probed = {}
    off = dst.get("watch_off", 0)
    while time.time() - t0 < limit + 15:
        for n in hands_off: look(n, t0, seen, was)
        reqs = stub_reqs(off, True)
        for n in names:
            o = obs[n]
            if o["back_s"] is not None: continue
            hits = [a for a, t in reqs if a > after.get(n, t0) and tok(n) in t]
            if not hits and turns:
                # A turn the disruption held up that then gets its answer is back too, without a new request
                # (a switch that waits for the turn to end, a stalled API that answers late).
                la = status(n).get("last_activity") or {}
                done_at = time.time() - la.get("age_seconds", 1e9) if la.get("type") == "turn_complete" else 0
                if done_at > after.get(n, t0) + 0.5: hits = [done_at]
            if hits:
                o["back_s"] = round(min(hits) - t0, 1)
                if n not in probed: o["auto_s"] = o["back_s"]
                say("back", n, o["back_s"], "s", "(probe)" if n in probed else "(by itself)")
            elif n not in probed and n not in hands_off and time.time() - t0 > auto_wait:
                probed[n] = time.time(); send(n, f"{tok(n)} probe-{secrets.token_hex(2)}: reply ok")
        if all(o["back_s"] is not None for o in obs.values()): break
        time.sleep(3)
    for n in names:
        st = status(n); o = obs[n]; ui = st.get("ui") or {}
        o["missing"] = not st.get("ok") and "unknown" in json.dumps(st).lower()
        o["state"] = ui.get("status") or ("ok" if st.get("ok") else "unreachable")
        o["alive"] = bool(st.get("ok"))
        o["account"] = acct_of(st) if st.get("ok") else None
        if want is not None:  # one account, or any of several
            any_of = want if isinstance(want, list) else [want]
            o["want_account"] = "／".join(any_of); o["account_ok"] = o["account"] in any_of
        o["probed"] = n in probed
        o["first_probe_s"] = round(min(probed.values()) - t0, 1) if probed else None
    return list(obs.values())

def login_errors(t0):
    """{pane: how many times Claude Code answered it with a dead-login error since t0}, from the conversations."""
    out = {}; since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t0))
    for f in (HOME / ".claude/projects").glob("*/*.jsonl"):
        pane = None
        for l in f.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.search(r"DRILL-([dh]\d+)", l) if pane is None else None; pane = m.group(1) if m else pane
            if not re.search(r"please run\s+/login", l, re.I): continue
            try: d = json.loads(l)
            except ValueError: continue
            if pane and d.get("type") == "assistant" and str(d.get("timestamp", "")) >= since: out[pane] = out.get(pane, 0) + 1
    return out

def finish(key, t0, panes, boff, precondition=None, note="", fail=None):
    """Judge, attach log excerpts for failed panes (full text in drill-logs/), write the drill.jsonl row."""
    dead = login_errors(t0)
    # Every round keeps what the app made of the limit reports, the ones it did not believe included: they are in no log.
    fs = {k: v for k, v in ext("cli_failover_state", {}).items() if k not in ("capabilities", "budget")}; (ROOT / "drill-logs").mkdir(exist_ok=True)
    (ROOT / f"drill-logs/{key}-failover-state.json").write_text(DV.redact(json.dumps(fs, ensure_ascii=False, indent=1)), "utf-8")
    say("limit reports", [(i.get("reason"), i.get("trusted"), i.get("detectedAt")) for k in ("incidents", "recentIncidents") for i in fs.get(k) or []])
    for p in panes:
        p["login_errors"] = dead.get(p["pane"], 0); p["status"], p["reason"] = DV.pane(p)
    st, why, slow = DV.scenario(panes, precondition)
    if fail and not precondition: st, why = DV.FAIL, fail
    logs = ROOT / "drill-logs"; logs.mkdir(exist_ok=True); bl = blog_since(boff)
    (logs / f"{key}-backend.log").write_text("\n".join(DV.redact(l) for l in bl), "utf-8")
    for p in panes:
        if p["status"] != DV.FAIL: continue
        rl = ext("cli_read_log", {"target": f"wm/{p['pane']}", "workspace_path": ws, "tail_lines": 40})
        tail = str(rl.get("text") or rl.get("log") or rl.get("lines") or json.dumps(rl, ensure_ascii=False))
        (logs / f"{key}-{p['pane']}.txt").write_text(DV.redact(tail), "utf-8")
        p["log"] = DV.excerpt(bl + tail.splitlines(), 5, p["pane"])
    row = {"scenario": key.upper(), "title": TITLES[key], "status": st, "reason": why, "slowest_s": slow, "panes": panes,
           "precondition": precondition, "fail": fail, "note": note, "limit": LIMIT, "t0": t0, "at": time.strftime("%H:%M:%S")}
    with (ROOT / "drill.jsonl").open("a", encoding="utf-8") as f: f.write(json.dumps(row, ensure_ascii=False) + "\n")
    rec(f"{key.upper()} {TITLES[key]}", None if st == DV.SKIP else st == DV.PASS, json.dumps([(p["pane"], p["status"], p.get("back_s")) for p in panes]), why)
    RULES.unlink(missing_ok=True); LIMITED.unlink(missing_ok=True)

def begin():
    dst["watch_off"] = stub_off(); save(); return time.time(), blog_off()

# ---- fake logins (acct.py's shapes; values made here, never printed) ----
def now_ms(): return int(time.time() * 1000)
def cred():
    t = now_ms()
    return {"claudeAiOauth": {"accessToken": "fake-at-" + secrets.token_hex(12), "refreshToken": "fake-rt-" + secrets.token_hex(12),
            "expiresAt": t + 8 * 3600_000, "refreshTokenExpiresAt": t + 30 * 86400_000, "scopes": ["user:inference", "user:profile"], "subscriptionType": "max"}}
def acct(email, name): return {"emailAddress": email, "accountUuid": str(uuid.uuid4()), "organizationUuid": str(uuid.uuid4()), "displayName": name}
KC_JOBS = {}; KC_IN = ROOT / "kc-jobs.json"; KC_OUT = ROOT / "kc-done.json"
def kc_queue(svc, obj): KC_JOBS[svc] = json.dumps(obj, separators=(",", ":"))
def kc_set(svc, value):
    return subprocess.run(["security", "add-generic-password", "-U", "-a", os.environ.get("USER", ""), "-s", svc, "-w", value], capture_output=True, text=True).returncode
def canon(p): return unicodedata.normalize("NFC", os.path.normpath(os.path.abspath(str(p))))
def write_account_dir(pid, obj, account):
    d = PROF / pid / "config-dir"; d.mkdir(parents=True, exist_ok=True)
    svc = "Claude Code-credentials-" + hashlib.sha256(canon(d).encode()).hexdigest()[:8]
    cj = d / ".claude.json"; doc = json.loads(cj.read_text()) if cj.exists() else {}
    doc["oauthAccount"] = account; cj.write_text(json.dumps(doc, indent=1))
    kc_queue(svc, obj); say("keychain account dir queued", pid)
def write_live(obj, account):
    kc_queue("Claude Code-credentials", obj); say("keychain live queued")
    cj = HOME / ".claude.json"; d = json.loads(cj.read_text()) if cj.exists() else {}; d["oauthAccount"] = account; cj.write_text(json.dumps(d, indent=1))

def install_wrapper():
    bin_ = HOME / ".local/bin"; real = bin_ / "claude-real"; cur = bin_ / "claude"
    if not real.exists() and not real.is_symlink():
        if not (cur.exists() or cur.is_symlink()): raise RuntimeError("no ~/.local/bin/claude to wrap")
        os.rename(cur, real)
    shutil.copy(ROOT / "drillclaude.sh", cur); os.chmod(cur, 0o755)
    first = ROOT / "first-usage.txt"  # what the host asked for (DRILL_FIRST_USAGE)
    usage("__default__", *(first.read_text().split() if first.exists() else (8, 8)))
    say("wrapper", subprocess.run([str(cur), "-p", "/usage"], capture_output=True, text=True).stdout.strip().splitlines()[:1])

def seed_keychain():
    """Write the queued fake logins from a terminal pane: it runs in the app's desktop session, where the login keychain
    is unlocked (over ssh every write fails with 36). The job file holds fake values only and is deleted at once."""
    KC_OUT.unlink(missing_ok=True); KC_IN.write_text(json.dumps(KC_JOBS)); os.chmod(KC_IN, 0o600)
    r = ext("cli_open_agent", {"agent": "terminal", "name": "kc", "task": f"python3 {ROOT}/drill.py {ROOT} seedkc", "workspace_path": ws})
    say("kc pane", json.dumps(r, ensure_ascii=False)[:200])
    done = wait_for(lambda: KC_OUT.exists(), 90, 2); KC_IN.unlink(missing_ok=True)
    ext("cli_close_agent", {"target": "wm/kc", "workspace_path": ws})
    rcs = json.loads(KC_OUT.read_text()) if done else {}
    say("keychain writes", rcs)
    if not rcs or any(rcs.values()): raise SystemExit(f"setup failed: keychain writes {rcs or 'did not run'}")
def seedkc():
    jobs = json.loads(KC_IN.read_text()); KC_OUT.write_text(json.dumps({svc: kc_set(svc, v) for svc, v in jobs.items()}))
def first_turns(names, off, limit=150):
    return wait_for(lambda: all(any(tok(n) in t for _, t in stub_reqs(off)) for n in names) and
                    all((status(n).get("last_activity") or {}).get("type") == "turn_complete" for n in names), limit, 5)

def login_only():
    """guest-setup.py puts a fake API key into Claude Code's settings. It outranks the account's login: every account then sends
    that one key, a switch changes nothing on the wire, and a 429 is an API error instead of the plan's limit."""
    f = HOME / ".claude/settings.json"; d = json.loads(f.read_text()); d.get("env", {}).pop("ANTHROPIC_API_KEY", None); f.write_text(json.dumps(d, indent=1))
def loginfirst():
    """Before the app's first start (run by the host in the desktop session): the wrapper and Default's fake login. An app
    that starts without a login remembers the miss for 5 minutes and reads no quota meanwhile."""
    login_only(); install_wrapper(); write_live(cred(), acct("drill-a@example.invalid", "Drill A"))
    rcs = {svc: kc_set(svc, v) for svc, v in KC_JOBS.items()}; say("login first", rcs)
    if any(rcs.values()): raise SystemExit("login first failed")
    (ROOT / "login-first.ok").write_text("ok")

def do_setup():
    install_wrapper()
    if not (ROOT / "login-first.ok").exists(): write_live(cred(), acct("drill-a@example.invalid", "Drill A"))
    b = B(); ids = {}
    for key, name in (("B", "VM-B"), ("C", "VM-C")):
        r = b.call("cli_profiles.create", agent_key="claude", name=name)["payload"]; ids[key] = r["profile"]["id"]
        write_account_dir(ids[key], cred(), acct(f"drill-{key.lower()}@example.invalid", f"Drill {key}")); usage(ids[key], 8, 8)
    dst["accounts"] = ids; save(); say("accounts", ids)
    r = B().call("quota_failover.set_policy", mode="auto"); say("policy", json.dumps(r.get("payload"), ensure_ascii=False)[:200])
    open_ws(ws); seed_keychain(); off = stub_off()
    for n in NAMES:
        r = ext("cli_open_agent", {"agent": "claude", "name": n, "task": f"{tok(n)} start: reply with the word ready.", "workspace_path": ws})
        say("open", n, json.dumps(r, ensure_ascii=False)[:200]); time.sleep(3)
    ok = first_turns(NAMES, off)
    rec("setup: d1..d4 open and answered their first turn", bool(ok), json.dumps({n: acct_of(status(n)) for n in NAMES}))
    B().call("usage.refresh"); dst["setup_at"] = time.time(); save()
    if not ok: raise SystemExit("setup failed")

def cli_ages(k):
    """Seconds since each of the last k interactive CLIs started (d3 and d4 are opened last)."""
    r = [json.loads(l) for l in CLIPIDS.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    r = [x for x in r if not {"-p", "--print"} & set(x["args"])]
    return [round(time.time() - x["at"]) for x in r][-k:]
def fresh_panes():
    """Four new panes on the first account, once the app may switch by itself again (10 min after its last switch)."""
    for n in NAMES: ext("cli_close_agent", {"target": f"wm/{n}", "workspace_path": ws})
    wait_for(lambda: not any(status(n).get("ok") for n in NAMES), 60, 3); set_default(None)  # None is the first account; its slot name is refused without a word
    left = dst.get("last_auto", 0) + 610 - time.time()  # before they open: an early limit comes within 3 min of the start
    if left > 0: say("waiting", round(left), "s: the app may not switch by itself yet"); time.sleep(left)
    off = stub_off()
    for n in NAMES:
        r = ext("cli_open_agent", {"agent": "claude", "name": n, "task": f"{tok(n)} start: reply with the word ready.", "workspace_path": ws})
        say("open", n, json.dumps(r, ensure_ascii=False)[:120]); time.sleep(3)
    first_turns(NAMES, off); dst["setup_at"] = time.time(); save()
def s1a(): s1("s1a", True)
def s1u(): s1("s1u", True, "fail")   # run it first, with DRILL_FIRST_USAGE=fail: the app then never had a reading
def s1o(): s1("s1o", True, "stale")
def s1(key="s1", early=False, reading="good"):
    """reading: what the first account's /usage says once it is spent: 100 %, an error, or the old 60 %."""
    # The active account must not read as spent before the panes are told: the usage poll alone then switches at once.
    if "early_ran" in dst: fresh_panes()
    # Limit text within 180 s of a CLI's start is taken for a repaint, a missed login is remembered for 300 s: start after both.
    left = dst.get("setup_at", 0) + 370 - time.time()
    if left > 0 and not early: say("waiting", round(left), "s: the panes must be past the start-up windows"); time.sleep(left)
    ids = dst["accounts"]; usage("__default__", *(("fail", 0) if reading == "fail" else (60, 40))); usage(ids["B"], 8, 8); usage(ids["C"], 70, 70)
    B().call("usage.refresh"); time.sleep(12 if early else 40)
    busy, told = NAMES[:2], NAMES[2:]; k = secrets.token_hex(3)
    rules([{"match": f"work-{k}", "sleep": 45, "text": "work done"}, {"match": f"lim-{k}", "text": LIMIT_LINE}])
    if any(acct_of(status(n)) != "__default__" or not status(n).get("ok") for n in NAMES):
        t0, boff = begin(); finish(key, t0, [], boff, f"開始前分格不在原帳號上：{[acct_of(status(n)) for n in NAMES]}"); return
    off = stub_off()
    for n in busy: send(n, f"{tok(n)} work-{k}: keep working on the task")
    working = wait_for(lambda: all(any(f"work-{k}" in last_user(t) and tok(n) in t for _, t in stub_reqs(off)) for n in busy), 60, 1)
    if reading == "good": usage("__default__", 100, 40)
    real = out_of_quota(told[0]); t0, boff = begin()
    for n in told: send(n, f"{tok(n)} lim-{k}: continue the task")
    seen = wait_for(lambda: (lambda r: r if all(n in r for n in told) else None)(
        {n: a for a, t in stub_reqs(dst["watch_off"]) for n in told if f"lim-{k}" in last_user(t) and tok(n) in t}), 90, 1) or {}
    ages = cli_ages(2); say("CLI ages at the limit", ages); dst["early_ran"] = early; watched = {}; was = {n: "__default__" for n in NAMES}
    say("at the limit", {n: [(status(n).get("ui") or {}).get("status"), acct_of(status(n))] for n in NAMES})
    RULES.unlink(missing_ok=True)
    after = {n: seen.get(n, t0) + 0.5 for n in NAMES}
    # Only new requests count here: the turn that printed the limit line ends right after the trigger.
    panes = watch(t0, after, want=[ids["B"], ids["C"]], turns=False, auto_wait=280, hands_off=told, seen=watched, was=was)  # no probe for 3 min after the switch
    shot(f"{key}-end", ws)  # what the user was told
    if len({p["account"] for p in panes}) > 1:
        for p in panes: p["account_ok"] = False
    cont = {}
    for a, t in stub_reqs(dst["watch_off"], True):
        for n in NAMES:
            if tok(n) in t and "請從中斷處繼續" in last_user(t): cont.setdefault(n, round(a - t0, 1))
    rows = limit_rows(t0); say("real limit errors", real, rows); not_real = [n for n in told if not any(r[1] == 429 for r in rows.get(n, []))]
    say("told to go on by the app", cont); left_out = [n for n in told if n not in cont]
    helped = DV.helped(panes, told)
    say("menu and move", watched)
    if any(p["account"] != "__default__" for p in panes): dst["last_switch"] = dst["last_auto"] = time.time()
    save()
    usage("__default__", 8, 8)
    late = early and max(ages or [999]) > 170
    finish(key, t0, panes, boff, f"沒有擺好：CLI 已經開了 {ages} 秒" if late else None if seen and working and real and not not_real else f"沒有擺好：正在工作={bool(working)}、收到用完={sorted(seen)}、沒有真的額度錯誤={not_real}",
           note=f"用完當下 {'、'.join(busy)} 正在跑 45 秒的回合，{'、'.join(told)} 收到額度用完；換到任一個可用的備用帳號、四格同一個，就算對；App 自己送出「繼續」的秒數：{cont}；CLI 啟動到用完 {ages} 秒；選單出現與換過去的秒數：{watched}",
           fail=f"被額度打斷的格沒有自動接著做：{'、'.join(left_out)}" if left_out else
           f"沒有自己換號：{'、'.join(helped)} 停到演練對別格送出測試訊息之後才動" if helped else None)

# ---- by hand: what a person sees and gets who switches accounts in Settings after a pane stopped at the limit ----
MLOG = ROOT / "manual-switch.jsonl"
def mnote(what, **k):
    d = {"at": time.strftime("%H:%M:%S"), "t": round(time.time(), 1), "what": what, **k}; say(what, json.dumps(DV.redact(json.dumps(k, ensure_ascii=False)), ensure_ascii=False)[:600])
    with MLOG.open("a", encoding="utf-8") as f: f.write(json.dumps(d, ensure_ascii=False) + "\n")
def press(find):
    """A real mouse click in the middle of the element the JS expression finds; its text, or None."""
    c = Cdp(main_page(ws)); r = c.ev("(async()=>{const e=" + find + "; if(!e) return null; e.scrollIntoView({block:'center'}); await new Promise(f=>setTimeout(f,400));"
        "const b=e.getBoundingClientRect(); return JSON.stringify({x:b.x+b.width/2,y:b.y+b.height/2,t:(e.innerText||e.title||e.getAttribute('aria-label')||'').trim()})})()")
    if not r: return None
    p = json.loads(r)
    for t in ("mouseMoved", "mousePressed", "mouseReleased"): c.call("Input.dispatchMouseEvent", type=t, x=p["x"], y=p["y"], button="none" if t == "mouseMoved" else "left", clickCount=0 if t == "mouseMoved" else 1)
    return p["t"] or "(no text)"
def on_screen(sel): return json.loads(Cdp(main_page(ws)).ev("JSON.stringify([...document.querySelectorAll(" + json.dumps(sel) + ")].filter(e=>e.offsetParent||getComputedStyle(e).position==='fixed').map(e=>e.innerText.trim()).filter(Boolean))") or "[]")
def cli_starts(): return [json.loads(l) for l in CLIPIDS.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
def zh():
    """The app in Traditional Chinese and the light theme, set while it is closed, as after a person picked them earlier."""
    if not quit_app(): raise SystemExit("the app did not quit")
    f = HOME / "Library/Application Support/agent-team/ui_settings.json"; d = json.loads(f.read_text())
    d["agent-team:language"] = "zh-TW"; d["agent-team:theme"] = json.dumps("light"); f.write_text(json.dumps(d, ensure_ascii=False))
    subprocess.run(["open", "-a", "/Applications/Navide.app"]); wait_for(cdp_up, 90, 2)
    if not wait_for(lambda: main_page(ws), 60, 3): open_ws(ws)
    time.sleep(5); shot("zh-start", ws)
PANE = "document.querySelector('[data-pane-id=\"%s\"]')"
def pane_ui(n):
    """The pane as the user sees it: every word on it outside the terminal, and its buttons."""
    pid = status(n).get("pane_id") or (status(n).get("ui") or {}).get("pane_id") or dst.get("pane_ids", {}).get(n, "")
    return json.loads(Cdp(main_page(ws)).ev("(()=>{let o=[];for(const e of document.querySelectorAll('[data-pane-id=\"" + pid + "\"]')){for(const b of e.querySelectorAll('button,[class*=badge],[class*=limit],[class*=relaunch],[class*=banner]'))"
        "{if(b.offsetParent&&!b.closest('.xterm')){const t=(b.innerText||'').trim();if(t&&t.length<120)o.push(t)}}}return JSON.stringify([...new Set(o)])})()") or "[]")
def at_menu(n):
    r = ext("cli_read_log", {"target": f"wm/{n}", "workspace_path": ws, "tail_lines": 25}); t = json.dumps(r, ensure_ascii=False).lower()
    return "resume from summary" in t and "resume full session" in t
def stopped_pane(n, reading=("fail", 0)):
    """A new pane whose login runs out 60-120 s after its CLI started; then 60 s of nobody touching it."""
    usage("__default__", *reading); B().call("usage.refresh"); off = stub_off(); n0 = len(cli_starts())
    r = ext("cli_open_agent", {"agent": "claude", "name": n, "task": f"{tok(n)} start: reply with the word ready.", "workspace_path": ws}); say("open", n, json.dumps(r, ensure_ascii=False)[:160])
    dst.setdefault("pane_ids", {})[n] = r.get("pane_id", ""); save()
    first_turns([n], off); born = min([x["at"] for x in cli_starts()[n0:] if not {"-p", "--print"} & set(x["args"])] or [time.time()])
    time.sleep(max(0, born + 70 - time.time())); real = out_of_quota(n); t0 = begin()[0]; send(n, f"{tok(n)} lim: continue the task")
    wait_for(lambda: limit_rows(t0).get(n), 40, 1); mnote("stopped", pane=n, real=real, after_start_s=round(time.time() - born), rows=limit_rows(t0)); shot(f"{n}-stopped", ws)
    time.sleep(60); st = status(n); mnote("60 s later", pane=n, account=acct_of(st), ui=(st.get("ui") or {}).get("status"), on_pane=pane_ui(n), new_cli=[x for x in cli_starts() if x["at"] > t0 and not {"-p", "--print"} & set(x["args"])] != []); shot(f"{n}-60s", ws)
    return t0, born
def follow(n, t, secs):
    """What the pane does in the secs after t, each change once."""
    last = None; first = {}
    while time.time() - t < secs:
        st = status(n); ui = st.get("ui") or {}; dlg = on_screen("[role=dialog], [role=alertdialog], .nv-toast, [class*=toast]")
        new = [x for x in cli_starts() if x["at"] > t and not {"-p", "--print"} & set(x["args"])]
        asked = [a for a, x in stub_reqs(dst["watch_off"], True) if a > t and tok(n) in x]
        now = {"account": acct_of(st), "ui": ui.get("status"), "cli_starts": [[x.get("slot"), any("resume" in a for a in x["args"])] for x in new], "answered": len(asked), "by_app": [round(a - t, 1) for a, x in stub_reqs(dst["watch_off"], True) if a > t and tok(n) in x and "請從中斷處繼續" in last_user(x)], "resume_menu": at_menu(n), "on_pane": pane_ui(n), "dialogs": dlg}
        for k, v in (("account", now["account"] != "__default__"), ("reopened", bool(new)), ("answered", bool(asked)), ("told_by_app", bool(now["by_app"])), ("resume_menu", now["resume_menu"]), ("continue_button", any("繼續" in x for x in now["on_pane"]))):
            if v and k not in first: first[k] = round(time.time() - t, 1)
        if now != last: mnote("pane", pane=n, s=round(time.time() - t, 1), **now); last = now
        time.sleep(1)
    return first
def by_hand(n, t0, secs):
    """Settings, Accounts, the button on VM-B's card, by mouse; then secs of watching without touching anything."""
    mnote("pressed", button=press("document.querySelector('.titlebar-gear')")); time.sleep(1.5); shot(f"{n}-settings", ws)
    mnote("pressed", button=press("[...document.querySelectorAll('.s-nav .settings-nav-item')].find(e=>/(帳號|Accounts)$/.test(e.innerText.trim())&&!/本機|Local/.test(e.innerText))")); time.sleep(3)
    shot(f"{n}-accounts-top", ws)
    # The account list on the left picks the card shown on the right; the button is on that card.
    mnote("pressed", button=press("[...document.querySelectorAll('.acct-row')].find(e=>/drill-b@/.test(e.innerText))")); time.sleep(1.5)
    card = "[...document.querySelectorAll('[data-settings-section=cli-accounts] .cli-card')].find(e=>/drill-b@/.test(e.innerText)&&e.offsetParent)"
    Cdp(main_page(ws)).ev(f"({card})?.scrollIntoView({{block:'center'}})"); time.sleep(1); shot(f"{n}-accounts", ws); mnote("cards", cards=on_screen("[data-settings-section=cli-accounts] .cli-card"))
    boff = blog_off(); dst["watch_off"] = stub_off(); save(); hit = press(f"[...(({card})?.querySelectorAll('button')||[])].find(b=>/切換到此帳號|Switch to/i.test(b.innerText))"); t = time.time(); mnote("pressed", button=hit)
    for i, w in enumerate((0.4, 1.2, 3)): time.sleep(w); shot(f"{n}-after-{i}", ws); mnote("after the press", s=round(time.time() - t, 1), dialogs=on_screen("[role=dialog], [role=alertdialog], [class*=toast]"))
    mnote("closed settings", button=press("document.querySelector('.s-close')")); first = follow(n, t, 25); shot(f"{n}-25s", ws)
    first = {**follow(n, t, secs), **first}; shot(f"{n}-end", ws); st = status(n)
    mnote("result", pane=n, first=first, account=acct_of(st), ui=st.get("ui"), on_pane=pane_ui(n), limit_rows=limit_rows(t0))
    (ROOT / "drill-logs").mkdir(exist_ok=True); (ROOT / f"drill-logs/{n}-backend.log").write_text("\n".join(DV.redact(l) for l in blog_since(boff)), "utf-8")
    (ROOT / f"drill-logs/{n}-failover-state.json").write_text(DV.redact(json.dumps({k: v for k, v in ext("cli_failover_state", {}).items() if k not in ("capabilities", "budget")}, ensure_ascii=False)), "utf-8")
    dst["manual_at"] = t; save(); return first
def sm():
    """1: the pane shows that the quota is spent, in a long conversation, and switching by hand meets the resume menu."""
    ids = dst["accounts"]; usage(ids["B"], 8, 8); usage(ids["C"], 70, 70)
    for n in NAMES: ext("cli_close_agent", {"target": f"wm/{n}", "workspace_path": ws})
    (ROOT / "resume-menu.on").touch(); (ROOT / "stub.log.tokens").write_text("120000"); t0, born = stopped_pane("m1")
    by_hand("m1", t0, 240); pick("m1"); (ROOT / "resume-menu.on").unlink(missing_ok=True)
def smb():
    """sm from the stopped m1 on."""
    by_hand("m1", time.time() - 900, 240); pick("m1"); (ROOT / "resume-menu.on").unlink(missing_ok=True)
def pick(n):
    if at_menu(n):  # the user's own choice: one line down (the full session), Enter
        mnote("a person picks on the menu", focus=press("document.querySelector('[data-pane-id=\"" + dst["pane_ids"][n] + "\"] .xterm-screen')")); c = Cdp(main_page(ws)); time.sleep(0.5)
        for key, code in (("ArrowDown", 40), ("Enter", 13)):
            for k in ("keyDown", "keyUp"): c.call("Input.dispatchKeyEvent", type=k, key=key, code=key, windowsVirtualKeyCode=code, **({"text": "\r"} if key == "Enter" and k == "keyDown" else {}))
            time.sleep(0.6); shot(f"{n}-pick-{key}", ws)
        t = time.time(); mnote("after the pick", first=follow(n, t, 90)); shot(f"{n}-picked", ws)
def sm2():
    """2: the reading still says 60 %, the pane shows nothing; the CLI keeps its own time for the resume menu."""
    LIMITED.unlink(missing_ok=True); set_default(None); time.sleep(65); ext("cli_close_agent", {"target": "wm/m1", "workspace_path": ws})
    t0, born = stopped_pane("m2", (60, 40)); by_hand("m2", t0, 200)
def sm3():
    """Switching back by hand with three panes on the account, one holding words nobody sent: do all of them move, are the
    words kept, and does the first account still answer without a new sign-in?"""
    LIMITED.unlink(missing_ok=True); usage("__default__", 8, 8); names = ["m2", "m3", "m4"]; off = stub_off()
    for n in names[1:]:
        r = ext("cli_open_agent", {"agent": "claude", "name": n, "task": f"{tok(n)} start: reply with the word ready.", "workspace_path": ws}); dst["pane_ids"][n] = r.get("pane_id", ""); time.sleep(3)
    first_turns(names[1:], off); save(); time.sleep(15); before = {n: [acct_of(status(n)), status(n).get("pane_id")] for n in names}
    mnote("draft", focus=press("document.querySelector('[data-pane-id=\"" + dst["pane_ids"]["m4"] + "\"] .xterm-screen')")); c = Cdp(main_page(ws)); time.sleep(0.5); c.call("Input.insertText", text="my unsent words 4711"); time.sleep(3); shot("m4-draft", ws)
    mnote("before", panes=before); boff = blog_off(); dst["watch_off"] = stub_off(); save()
    mnote("pressed", button=press("document.querySelector('.titlebar-gear')")); time.sleep(1.5)
    mnote("pressed", button=press("[...document.querySelectorAll('.s-nav .settings-nav-item')].find(e=>e.innerText.trim()==='帳號')")); time.sleep(3)
    mnote("pressed", button=press("[...document.querySelectorAll('.acct-row')].find(e=>/drill-a@/.test(e.innerText))")); time.sleep(1.5); shot("back-accounts", ws); mnote("cards", cards=on_screen("[data-settings-section=cli-accounts] .cli-card"))
    mnote("pressed", button=press("[...document.querySelectorAll('[data-settings-section=cli-accounts] .cli-card')].filter(e=>/drill-a@/.test(e.innerText)&&e.offsetParent).flatMap(e=>[...e.querySelectorAll('button')]).find(b=>/切換到此帳號/.test(b.innerText))")); t = time.time()
    time.sleep(2); shot("back-after", ws); mnote("dialogs", dialogs=on_screen("[role=dialog], [role=alertdialog], [class*=toast]")); press("document.querySelector('.s-close')")
    last = None
    while time.time() - t < 75:
        now = {n: [acct_of(st := status(n)), (st.get("ui") or {}).get("status")] for n in names}; now["starts"] = [[x.get("slot"), "resume" if any("resume" in a for a in x["args"]) else "new"] for x in cli_starts() if x["at"] > t and "--version" not in x["args"] and not {"-p", "--print"} & set(x["args"])]
        if now != last: mnote("panes", s=round(time.time() - t, 1), **now); last = now
        time.sleep(1.5)
    shot("back-75s", ws)
    for n in names[:2]: send(n, f"{tok(n)} after the way back: reply ok")
    time.sleep(25); rows = []
    for l in STUB.read_text(encoding="utf-8", errors="replace").splitlines():
        try: d = json.loads(l)
        except ValueError: continue
        if d.get("at", 0) > t and "after the way back" in json.dumps(d.get("messages", [])[-1:]): rows.append([re.findall(r"DRILL-(m\d)", json.dumps(d["messages"]))[-1:], d.get("auth"), d.get("limited")])
    mnote("answers", rows=rows, login_errors=login_errors(t)); shot("back-end", ws)
def hold():
    """Keep the clone up for work by hand until ~/wh/hold.done exists."""
    while not (ROOT / "hold.done").exists(): time.sleep(3)

def s2():
    ids = dst["accounts"]; gap_since_switch(); now_on = {acct_of(status(n)) for n in NAMES}
    to = ids["B"] if now_on == {ids["C"]} else ids["C"]
    if to in now_on: to = "__none__"
    if all(acct_of(status(n)) == to for n in NAMES) or to == "__none__":
        t0, boff = begin(); finish("s2", t0, [], boff, "開始前分格已經在要換去的帳號上，沒有真的換"); return
    make_busy(NAMES[:2], 45); t0, boff = begin(); set_default(to)
    finish("s2", t0, watch(t0, {}, want=to), boff, note="切換時 d1、d2 正在跑 45 秒的回合")

def app_pids():
    out = subprocess.run(["pgrep", "-x", "Navide"], capture_output=True, text=True).stdout.split()
    return [int(p) for p in out]
def quit_app():
    # The "Quit?" confirmation is a native dialog ssh cannot click; turning it off for this quit stands in for the
    # person pressing Quit on it.
    say("quit confirm off", Cdp(app_windows()[0]).ev("(window.agentTeam.setQuitConfirm({enabled:false}), 'ok')"))
    v = json.loads(urllib.request.urlopen("http://127.0.0.1:9223/json/version", timeout=10).read())
    w = WS("127.0.0.1", 9223, v["webSocketDebuggerUrl"].split("9223", 1)[1]); w.send(json.dumps({"id": 1, "method": "Browser.close"}))
    gone = wait_for(lambda: not app_pids(), 40, 2)
    if not gone:
        subprocess.run(["osascript", "-e", 'tell application "Navide" to quit'], capture_output=True)
        gone = wait_for(lambda: not app_pids(), 30, 2)
    return bool(gone)
def cdp_up():
    try: return b"webSocketDebuggerUrl" in urllib.request.urlopen("http://127.0.0.1:9223/json", timeout=3).read()
    except Exception: return False
def restart(key, settle, note):
    """Quit the app settle s after d1's 60 s turn reached the stub, start it again, watch every pane."""
    make_busy(NAMES[:1], 60); time.sleep(settle); t0, boff = begin()
    if not quit_app():
        finish(key, t0, [], boff, "App 沒有結束（可能停在結束確認框），重開沒有跑到"); return
    say("app quit after", round(time.time() - t0, 1), "s"); subprocess.run(["open", "-a", "/Applications/Navide.app"])
    wait_for(cdp_up, 90, 2)
    if not wait_for(lambda: main_page(ws), 60, 3): open_ws(ws)
    finish(key, t0, watch(t0, {}), boff, note=note + "；結束確認框以關閉確認代替按下「結束」")
def s3a(): restart("s3a", 0, "d1 的 60 秒回合請求一到 stub 就結束 App（訊息剛送進分格的空檔）")
def s3b(): restart("s3b", 7, "d1 的 60 秒回合已跑 7 秒才結束 App（回合中途）")

def default_iface():
    out = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True).stdout
    m = re.search(r"interface:\s*(\S+)", out); return m.group(1) if m else None
def s4():
    iface = default_iface(); spid = int((ROOT / "stub.pid").read_text().strip()) if (ROOT / "stub.pid").exists() else None
    if not iface or not spid:
        t0, boff = begin(); finish("s4", t0, [], boff, f"無法斷網：網卡={iface}、stub.pid={spid}"); return
    make_busy(NAMES[:2], 20); t_down, boff = begin()
    # The guard puts the network back even if this script dies; it is killed by its own pid once we restored it.
    guard = subprocess.Popen(["/bin/sh", "-c", f"sleep 170; sudo -n ifconfig {iface} up; kill -CONT {spid}"], start_new_session=True)
    os.kill(spid, signal.SIGSTOP); down = subprocess.run(["sudo", "-n", "ifconfig", iface, "down"]).returncode == 0; say("network down", iface, down)
    if not down:
        os.kill(spid, signal.SIGCONT); guard.kill(); guard.wait()
        finish("s4", t_down, [], boff, f"sudo -n ifconfig {iface} down 失敗，網路沒有斷"); return
    time.sleep(15)
    for n in NAMES[2:]: send(n, f"{tok(n)} offline-{secrets.token_hex(2)}: keep going")
    time.sleep(75)
    subprocess.run(["sudo", "-n", "ifconfig", iface, "up"]); os.kill(spid, signal.SIGCONT); t0 = time.time(); say("network back")
    guard.kill(); guard.wait()
    finish("s4", t0, watch(t0, {n: t_down for n in NAMES}), boff, note=f"{iface} 關閉且 stub 暫停 90 秒（stub 在本機，實際測到的是 API 無回應）；從恢復開始計時")

def cli_pid_of(pane_id):
    """The newest live CLI drillclaude.sh recorded for this pane (its MCP config names pane=<id>)."""
    best = None
    for l in CLIPIDS.read_text().splitlines() if CLIPIDS.exists() else []:
        try: d = json.loads(l)
        except ValueError: continue
        a = " ".join(d.get("args", []))
        txt = a + "".join(pathlib.Path(x).read_text(errors="replace") for x in d.get("args", []) if x.endswith(".json") and pathlib.Path(x).is_file())
        if f"pane={pane_id}" not in txt: continue
        try: os.kill(d["pid"], 0)
        except OSError: continue
        if not best or d["at"] > best["at"]: best = d
    return best["pid"] if best else None
def s5():
    make_busy(NAMES, 40); ids = {}
    for r in records():
        nm = r.get("custom_name") or r.get("auto_name")
        if nm in NAMES and r.get("spawn_status") != "removed": ids[nm] = cli_pid_of(r["pane_id"])
    targets = {n: p for n, p in ids.items() if p}; say("cli pids", ids)
    t0, boff = begin()
    if not targets: finish("s5", t0, [], boff, f"記錄的 CLI PID 對不到任何分格：{ids}"); return
    for n, p in targets.items(): os.kill(p, signal.SIGKILL); say("killed", n, p)
    finish("s5", t0, watch(t0, {}, auto_wait=180, names=list(targets)), boff, note=f"對記錄的 CLI PID 送 kill -9：{targets}")

def s6():
    gap_since_switch(); make_busy(NAMES[2:], 45); t0, boff = begin(); set_default(None)
    finish("s6", t0, watch(t0, {}, want="__default__"), boff, note="切換時 d3、d4 正在跑 45 秒的回合")

ASK = {"questions": [{"question": "Go on with the drill step?", "header": "Drill", "multiSelect": False,
                      "options": [{"label": "Yes", "description": "go on"}, {"label": "No", "description": "stop"}]}]}
def s8():
    """d1 parks on an AskUserQuestion menu; the others hit the limit. The others must move and come back within the
    limit while d1 waits; once d1 is answered it must move to the same account and come back too."""
    ids = dst["accounts"]; waiter, rest = NAMES[0], NAMES[1:]
    left = dst.get("last_auto", 0) + 610 - time.time()  # one automatic switch per 10 minutes
    if left > 0: say("waiting", round(left), "s: one automatic switch per 10 min"); time.sleep(left)
    gap_since_switch()
    active = acct_of(status(waiter)); other = ids["B"] if active != ids["B"] else ids["C"]
    usage(active, 60, 40); usage(other, 8, 8)  # spent only once the panes are told, as in s1
    for x in [ids["B"], ids["C"], "__default__"]:
        if x not in (active, other): usage(x, 70, 70)
    B().call("usage.refresh"); time.sleep(40)
    k = secrets.token_hex(3); rules([{"match": f"ask-{k}", "ask": ASK}, {"match": f"lim-{k}", "text": LIMIT_LINE}])
    send(waiter, f"{tok(waiter)} ask-{k}: ask me before going on")
    parked = wait_for(lambda: (lambda u: u if u.get("awaitingPrompt") or u.get("awaitingKind") else None)(status(waiter).get("ui") or {}), 90, 3)
    say("waiter parked", json.dumps(parked, ensure_ascii=False)[:300] if parked else None)
    t0, boff = begin()
    if not parked:
        finish("s8", t0, [], boff, f"{waiter} 沒有停在確認選單，情境沒有跑到"); return
    usage(active, 100, 40)
    for n in rest: send(n, f"{tok(n)} lim-{k}: continue the task")
    seen = wait_for(lambda: (lambda r: r if all(n in r for n in rest) else None)(
        {n: a for a, t in stub_reqs(dst["watch_off"]) for n in rest if f"lim-{k}" in last_user(t) and tok(n) in t}), 90, 2) or {}
    panes = watch(t0, {n: seen.get(n, t0) + 0.5 for n in rest}, want=other, names=rest, turns=False)
    # Answer the waiter only now, so the switch had to go ahead without it.
    st = status(waiter); ui = st.get("ui") or {}; still = bool(ui.get("awaitingPrompt") or ui.get("awaitingKind"))
    ans = ext("cli_answer_prompt", {"target": f"wm/{waiter}", "answer": "1", "prompt_fingerprint": st.get("prompt_fingerprint", ""), "workspace_path": ws})
    t_ans = time.time(); say("answered", waiter, json.dumps(ans, ensure_ascii=False)[:200])
    RULES.unlink(missing_ok=True)
    w = {"pane": waiter, "role": "等確認的格", "still_waiting_at_answer": still, "answer": ans.get("ok")}
    if not still:
        w.update(alive=bool(st.get("ok")), state=ui.get("status"), back_s=None, account=acct_of(st), want_account=other, account_ok=False,
                 missing=False, note="換號期間確認選單不見了（等確認的格被打斷）")
    elif not ans.get("ok"):
        w.update(alive=True, state="awaiting", back_s=None, account=acct_of(st), note=f"回答確認失敗：{ans.get('error_code') or ans.get('error')}")
    else:
        moved = wait_for(lambda: acct_of(status(waiter)) == other, LIMIT, 3); t_sw = time.time() if moved else t_ans
        say("waiter moved", bool(moved), round(t_sw - t_ans, 1), "s after the answer")
        o = watch(t_ans, {waiter: t_sw}, want=other, names=[waiter], turns=False, auto_wait=(t_sw - t_ans) + AUTO_WAIT)[0]
        w.update(o); w["switch_after_answer_s"] = round(t_sw - t_ans, 1) if moved else None
    finish("s8", t0, panes + [w], boff, note=f"{waiter} 停在確認選單時其他格用完額度；{waiter} 的接回秒數從回答確認起算")

def s10():
    """VM-C's login is dead, every pane prints Claude Code's dead-login error on it, then all go back to Default, whose
    login is fine. The old text is still in the conversations: nobody may be told that Default's sign-in has expired."""
    ids = dst["accounts"]; dead = cred(); dead["claudeAiOauth"].update(accessToken="", refreshToken=""); KC_JOBS.clear()
    write_account_dir(ids["C"], dead, acct("drill-c@example.invalid", "Drill C")); seed_keychain()
    gap_since_switch(); t_c = time.time(); boff_c = blog_off(); set_default(ids["C"]); time.sleep(10); k = secrets.token_hex(3)
    for n in NAMES: send(n, f"{tok(n)} dead-{k}: continue the task")
    printed = wait_for(lambda: (lambda d: d if all(n in d for n in NAMES) else None)(login_errors(t_c)), 90, 3)
    say("login errors on VM-C", login_errors(t_c)); shot("s10-on-c", ws); notices_c = [l for l in blog_since(boff_c) if "sign-in of CLI account" in l]
    if not printed:
        t0, boff = begin(); finish("s10", t0, [], boff, f"四格沒有都印出登入過期：{login_errors(t_c)}"); return
    gap_since_switch(); t0, boff = begin(); set_default(None); panes = watch(t0, {}, want="__default__")
    for n in NAMES: send(n, f"{tok(n)} after-{k}: reply ok"); time.sleep(20)
    time.sleep(40); shot("s10-end", ws)
    told = [l for l in blog_since(boff) if "sign-in of CLI account" in l]; wrong = [l for l in told if "VM-C" not in l]
    st = {n: status(n) for n in NAMES}; (ROOT / "drill-logs").mkdir(exist_ok=True)
    (ROOT / "drill-logs/s10-status.json").write_text(DV.redact(json.dumps({"on_c": notices_c, "back_on_default": told, "status": st}, ensure_ascii=False, indent=1)), "utf-8")
    for l in notices_c + told: say("notice", l[:220])
    finish("s10", t0, panes, boff, note=f"換回後通知 {len(told)} 行，其中說到正常帳號 {len(wrong)} 行",
           fail=f"正常帳號被通知登入過期（{len(wrong)} 行）" if wrong else None)

def pane_recs():
    return {(r.get("custom_name") or r.get("auto_name")): r for r in records() if r.get("spawn_status") != "removed"}
def alive(pid):
    try: os.kill(pid, 0); return True
    except (OSError, TypeError): return False
def stuck_marks():
    """{pane id: is its header showing the stuck mark} for the panes the window has open."""
    return json.loads(Cdp(main_page(ws)).ev("(()=>{const o={};for(const e of document.querySelectorAll('[data-pane-id]')){"
        "const i=e.getAttribute('data-pane-id');o[i]=!!o[i]||!!e.querySelector('.stuck-inline')}return JSON.stringify(o)})()") or "{}")
SUGGEST = "SUGGESTION MODE"  # in Claude Code's own request for the grey prompt suggestion
def s9():
    """Five panes of its own, quiet past the product's 20 minutes together. h1's CLI is frozen mid-turn (SIGSTOP on the pid
    drillclaude.sh recorded) and must be reopened on the same conversation and account. h2 finished its turn, h3 runs a
    command that prints nothing, h4 waits on a menu: none may be reopened or marked as stuck.
    h5 is h1 with one difference: a command its CLI started still runs. Its screen is dead still and nothing uses CPU, so
    only the "work is running below it" guard keeps it from being reopened. It is marked as stuck (the mark is about
    silence alone) and that is reported, not judged. The CLI is woken as soon as its command has ended."""
    H = ["h1", "h2", "h3", "h4", "h5"]; on = ROOT / "s9.on"; k = secrets.token_hex(3); cmd_s = DV.KEEP_WATCH_S + 120
    begun, done = pathlib.Path(ws) / f"h3-{k}.begun", pathlib.Path(ws) / f"h3-{k}.done"
    begun5, done5 = (pathlib.Path(ws) / f"h5-{k}.{x}" for x in ("begun", "done"))
    # A script file, not `python3 -c`: Navide Guard asks before inline code it cannot read, and the pane would wait there.
    nap_py = pathlib.Path(ws) / "nap.py"; nap_py.write_text(f"import time\ntime.sleep({cmd_s})\n"); nap = f"python3 {nap_py}"
    for x in [*dst["accounts"].values(), "__default__"]: usage(x, 8, 8)
    B().call("usage.refresh"); on.write_text("1"); pid0 = {}
    quiet = {"match": SUGGEST, "text": "run the tests now"}
    rest = [quiet, {"match": f"cmd-{k}", "cmd": f"touch {begun} && {nap} && touch {done}"},
            {"match": f"under-{k}", "cmd": f"touch {begun5} && {nap} && touch {done5}"},
            {"match": f"ask-{k}", "ask": ASK}]
    try:
        rules(rest); off = stub_off()
        for n in H:
            r = ext("cli_open_agent", {"agent": "claude", "name": n, "task": f"{tok(n)} start: reply with the word ready.", "workspace_path": ws})
            say("open", n, json.dumps(r, ensure_ascii=False)[:200]); time.sleep(3)
        if not first_turns(H, off):
            t0, boff = begin(); finish("s9", t0, [], boff, "h1～h5 沒有全部完成第一個回合，情境沒有跑到"); return
        rules([quiet, {"match": f"hang-{k}", "sleep": 3600, "text": "too late"}] + rest[1:])
        send("h3", f"{tok('h3')} cmd-{k}: run the long command"); send("h4", f"{tok('h4')} ask-{k}: ask me before going on")
        send("h5", f"{tok('h5')} under-{k}: run the long command")
        parked = wait_for(lambda: (lambda u: u.get("awaitingPrompt") or u.get("awaitingKind"))(status("h4").get("ui") or {}), 90, 3)
        running = wait_for(lambda: begun.exists() and begun5.exists(), 90, 2)
        send("h1", f"{tok('h1')} hang-{k}: keep working on the task")
        asked = wait_for(lambda: any(f"hang-{k}" in last_user(t) for _, t in stub_reqs(off)), 90, 2)
        time.sleep(20)  # well into the turn, its spinner has moved
        recs0 = pane_recs(); ids0 = {n: recs0[n]["pane_id"] for n in H if n in recs0}
        pid0 = {n: cli_pid_of(p) for n, p in ids0.items()}; acct0 = {n: acct_of(status(n)) for n in H}
        say("s9 start", json.dumps({"parked": bool(parked), "command": bool(running), "asked": bool(asked), "pids": pid0, "accounts": acct0}))
        if not (parked and running and asked and all(pid0.get(n) for n in H)):
            t0, boff = begin(); finish("s9", t0, [], boff, f"五格沒有擺好：選單={bool(parked)}、指令={bool(running)}、h1 送出={bool(asked)}、PID={pid0}"); return
        rules(rest)  # the reopened h1 must get an answer, not the same silence
        os.kill(pid0["h5"], signal.SIGSTOP)
        os.kill(pid0["h1"], signal.SIGSTOP); t0, boff = begin(); say("frozen h1", pid0["h1"])
        stuck, last_mark, watched, reopened, h1_pids = {}, {}, {n: 0.0 for n in H}, {}, []
        back = None; h1_text = ""; h3_done_s = None; h5_done_s = None; guard = None; spans = {}; prev = t0; reopen_s = None; end_at = None
        while True:
            time.sleep(10); now = time.time(); el = now - t0; recs = pane_recs()
            try: marks = stuck_marks()
            except Exception as e: say("marks unreadable", type(e).__name__); marks = {}
            for n in H:
                pid_ = (recs.get(n) or {}).get("pane_id")
                if pid_ in marks:
                    if marks[pid_] != last_mark.get(n, False):  # every time the mark comes and goes, for the report
                        spans.setdefault(n, []).append([round(el, 1), None]) if marks[pid_] else spans[n][-1].__setitem__(1, round(el, 1))
                    watched[n] += now - prev; last_mark[n] = marks[pid_]
                    if marks[pid_] and n not in stuck:
                        stuck[n] = round(el, 1); say("marked as stuck", n, stuck[n], "s"); shot(f"s9-stuck-{n}", ws)
                if n != "h1" and n not in reopened and (pid_ != ids0[n] or not alive(pid0[n])):
                    reopened[n] = round(el, 1); say("REOPENED or ended", n, reopened[n], "s")
            prev = now
            p = cli_pid_of((recs.get("h1") or {}).get("pane_id"))
            if p and p != pid0["h1"] and p not in h1_pids:
                h1_pids.append(p); reopen_s = reopen_s or round(el, 1); say("h1 has a new CLI", p, round(el), "s")
            if h1_pids and back is None:
                hit = next(((a, t) for a, t in stub_reqs(dst["watch_off"]) if a > t0 and tok("h1") in t and SUGGEST not in t), None)
                if hit: back, h1_text = round(hit[0] - t0, 1), hit[1]; say("back h1", back, "s")
            if h3_done_s is None and done.exists(): h3_done_s = round(el, 1); say("h3's command ended", h3_done_s, "s")
            if h5_done_s is None and done5.exists():
                h5_done_s = round(el, 1); say("h5's command ended", h5_done_s, "s")
                if cli_pid_of(ids0["h5"]) == pid0["h5"]: os.kill(pid0["h5"], signal.SIGCONT)
            if guard is None and h5_done_s is None and "h5" in stuck and el - stuck["h5"] >= 120:
                pr = B().call("pane.reclaim_probe", pane_id=ids0["h5"]).get("payload") or {}
                seen = {x: pr.get(x) for x in ("work_count", "cpu_quiet", "output_idle_s")}; say("h5 probe", json.dumps(seen))
                if (pr.get("work_count") or 0) > 0 and pr.get("cpu_quiet") is True and (pr.get("output_idle_s") or 0) >= DV.QUIET_S: guard = round(el, 1)
            ready = el >= DV.KEEP_WATCH_S and h3_done_s is not None and h5_done_s is not None and back is not None
            if end_at is None and (ready or el > DV.HUNG_LIMIT_S): end_at = now + 60  # a minute more: a second reopen, the mark going away
            if end_at and now >= end_at: break
        shot("s9-end", ws); recs = pane_recs(); panes = []
        for n in H:
            st = status(n); ui = st.get("ui") or {}; a = acct_of(st) if st.get("ok") else None
            panes.append({"pane": n, "missing": n not in recs, "alive": bool(st.get("ok")), "state": ui.get("status") or ("ok" if st.get("ok") else "unreachable"),
                          "account": a, "want_account": acct0[n], "account_ok": a == acct0[n], "stuck_s": stuck.get(n), "marked": spans.get(n, []), "watched_s": round(watched[n]),
                          "last_activity": (st.get("last_activity") or {}).get("type"), "awaiting": bool(ui.get("awaitingPrompt") or ui.get("awaitingKind"))})
        o1, o2, o3, o4, o5 = panes
        s0, s1_ = recs0["h1"].get("session_id"), (recs.get("h1") or {}).get("session_id")
        o1.update(rule="hung", role="CLI 真的卡死", reopen_s=reopen_s, reopens=len(h1_pids), back_s=back, old_alive=alive(pid0["h1"]),
                  same_session=bool(s0) and s0 == s1_, history_ok=f"hang-{k}" in h1_text, stuck_at_end=last_mark.get("h1", False),
                  note=f"{stuck.get('h1')} 秒標成卡住、{reopen_s} 秒重開、{back} 秒回應，同一個對話")
        for o, role in ((o2, "做完放著"), (o3, "跑沒有輸出的指令"), (o4, "等使用者回答")):
            o.update(rule="kept", role=role, reopened=o["pane"] in reopened, note=f"看了 {o['watched_s']} 秒，沒有重開也沒有標成卡住")
        o3["problem"] = None if h3_done_s is not None and o3["last_activity"] == "turn_complete" else "指令沒有跑完，或跑完後回合沒有結束"
        o4["problem"] = None if o4["awaiting"] else "確認選單不見了"
        o5.update(rule="kept", role="畫面不動、底下有指令在跑", mark_ok=True, reopened="h5" in reopened, guard_s=guard, done_s=h5_done_s,
                  note=f"沒有重開；標成卡住 {len(spans.get('h5', []))} 次（起訖秒數 {spans.get('h5', [])}）；{guard} 秒確認只剩「底下有程序」這道保護在擋；{h5_done_s} 秒指令跑完後恢復正常")
        o5["problem"] = DV.held_up(guard, stuck.get("h5"), h5_done_s, o5["last_activity"] == "turn_complete", last_mark.get("h5", False))
        diag = ext("ui_diagnostics", {"workspace_path": ws}); (ROOT / "drill-logs").mkdir(exist_ok=True)
        (ROOT / "drill-logs/s9-diagnostics.json").write_text(DV.redact(json.dumps(diag, ensure_ascii=False, indent=1)), "utf-8")
        grey = any(tok("h2") in t and SUGGEST in t for _, t in stub_reqs(off))
        o2["note"] += "，灰字建議有出現" if grey else "，灰字建議沒有出現"
        bad = any(DV.pane(o)[0] == DV.FAIL for o in panes)
        finish("s9", t0, panes, boff, None if grey or bad else "Claude Code 沒有產生灰字建議，做完放著的格沒有驗到那個情況",
               note=f"h1、h5 的 CLI 以 SIGSTOP 暫停；h3、h5 的指令跑 {cmd_s} 秒；秒數都從 h1 暫停起算")
    finally:
        on.unlink(missing_ok=True); RULES.unlink(missing_ok=True)
        for n in ("h1", "h5"):
            if pid0.get(n) and cli_pid_of(ids0[n]) == pid0[n]: os.kill(pid0[n], signal.SIGCONT)
        for n in H: ext("cli_close_agent", {"target": f"wm/{n}", "workspace_path": ws})

# ---- S7: first install to the first usable pane (measure only) ----
FORWARD = r"^(Next|Continue|Finish|Get Started|Done|Start|Start Using Navide|Open Navide|Let's Go|Go)"
def view(c):
    return json.loads(c.ev("JSON.stringify({h:[...document.querySelectorAll('h1,h2,h3')].map(e=>e.innerText.trim()).filter(Boolean).slice(0,4),"
                           "b:[...document.querySelectorAll('button')].filter(e=>e.offsetParent&&!e.disabled).map(e=>e.innerText.trim()).filter(Boolean).slice(0,40)})") or "{}")
def firstrun():
    host = json.loads((ROOT / "firstrun-host.json").read_text()) if (ROOT / "firstrun-host.json").exists() else {"steps": []}
    steps = list(host.get("steps", [])); usable = False
    try:
        ps = [p for p in pages() if "window=main" in p["url"]]; c = Cdp(ps[0] if ps else app_windows()[0])
        t = time.time(); v = wait_for(lambda: (lambda v: v if any(b.startswith("Skip for Now") for b in v.get("b", [])) or re.search(FORWARD, " ".join(v.get("b", []))) else None)(view(c)), 120, 1)
        steps.append({"name": "首次啟動：精靈出現", "s": round(time.time() - t, 1)})
        for i in range(1, 11):
            v = view(c); fw = [b for b in v.get("b", []) if re.match(FORWARD, b, re.I)]
            if not fw: break
            name = (v.get("h") or ["?"])[0]; shot(f"firstrun-wiz-{i}")
            c.ev(f"(()=>{{const b=[...document.querySelectorAll('button')].filter(e=>e.offsetParent).find(e=>new RegExp({json.dumps(FORWARD)},'i').test(e.innerText.trim())); b&&b.click()}})()")
            t = time.time()
            wait_for(lambda: view(c).get("h", [None])[:1] != [name] or not [b for b in view(c).get("b", []) if re.match(FORWARD, b, re.I)], 60, 0.5)
            steps.append({"name": f"精靈第 {i} 步「{name}」→ 下一步就緒", "s": round(time.time() - t, 1)})
        open_ws(ws); off = stub_off(); t = time.time()
        r = ext("cli_open_agent", {"agent": "claude", "name": "first", "task": "FIRST reply with the word ready.", "workspace_path": ws})
        steps.append({"name": "開第一個分格（送出任務）", "s": round(time.time() - t, 1)}); t = time.time()
        usable = bool(wait_for(lambda: any("FIRST" in x for _, x in stub_reqs(off)) and (status("first").get("last_activity") or {}).get("type") == "turn_complete", 180, 2))
        steps.append({"name": "第一個分格完成第一個回合", "s": round(time.time() - t, 1)}); shot("firstrun-first-pane", ws)
        ext("cli_close_agent", {"target": "wm/first", "workspace_path": ws})
    except Exception as e:
        steps.append({"name": f"中斷：{type(e).__name__}: {str(e)[:120]}", "s": None})
    steps += [{"name": m, "s": None, "manual": True} for m in (
        "Gatekeeper「從網路下載的 App」確認框（SSH 無法點按；spctl 判定見 macup.out）",
        "安裝 Claude Code CLI（演習的 base 已預裝，沒有計時）",
        "登入 Claude 帳號（演習用本機假後端，沒有計時；真實使用者要在瀏覽器登入）",
        "Claude Code 第一次啟動的設定（主題、信任資料夾；演習由 guest-setup.py 預先完成）")]
    st, why, total = DV.first_run(steps, usable)
    row = {"scenario": "S7", "title": TITLES["S7"], "status": st, "reason": why, "total_s": total, "steps": steps, "usable": usable,
           "limit": LIMIT, "at": time.strftime("%H:%M:%S"), "note": host.get("note", "")}
    with (ROOT / "drill.jsonl").open("a", encoding="utf-8") as f: f.write(json.dumps(row, ensure_ascii=False) + "\n")
    rec("S7 first install to the first usable pane", None if st == DV.SKIP else st == DV.PASS, json.dumps(steps, ensure_ascii=False)[:800], why)

PH = {"zh": zh, "sm": sm, "smb": smb, "sm3": sm3, "sm2": sm2, "hold": hold, "firstrun": firstrun, "loginfirst": loginfirst, "setup": do_setup, "seedkc": seedkc, "s8": s8, "s9": s9, "s10": s10, "s1": s1, "s1a": s1a, "s1u": s1u, "s1o": s1o, "s2": s2, "s3a": s3a, "s3b": s3b, "s4": s4, "s5": s5, "s6": s6}
order = ["setup", "s9", "s1", "s2", "s3a", "s3b", "s4", "s5", "s6", "s8"] if phase == "all" else phase.split(",")
if "," in phase: phase = "all"  # a chosen list still ends with drill-all.done
# The host polls for drill-<phase>.done, so it is written however the run ends.
import atexit; atexit.register(lambda: (ROOT / f"drill-{phase}.done").write_text(time.strftime("%H:%M:%S")))
for p in order:
    say("== phase", p); PHASE = "drill-" + p
    try: PH[p]()
    except SystemExit: raise
    except Exception as e:
        rec(f"{p}: driver error", False, f"{type(e).__name__}: {e}")
        if p in TITLES:
            with (ROOT / "drill.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"scenario": p.upper(), "title": TITLES[p], "panes": [], "precondition": None, "status": DV.FAIL,
                                    "reason": f"演習腳本出錯 {type(e).__name__}: {str(e)[:200]}", "driver_error": True}, ensure_ascii=False) + "\n")
        RULES.unlink(missing_ok=True)
print("drill fails", fails, flush=True); sys.exit(1 if fails else 0)
