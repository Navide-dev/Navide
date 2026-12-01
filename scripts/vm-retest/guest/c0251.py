# c0251.py <root> <phase>: the 0.2.51 checks, after macsmoke.py left workspace wm with pane m1 (claude on the stub).
#   bundle | ui | rich | term | sched | watchdog
import base64, json, os, re, sys, time, glob, pathlib
ROOTP, phase = sys.argv[1:3]; MYPHASE = phase
sys.argv = [sys.argv[0], ROOTP, "wm", "state"]
exec(open(ROOTP + "/lineage.py", encoding="utf-8").read().split('if phase == "setup":')[0])
phase = MYPHASE; PHASE = "c0251-" + phase
sys.path.insert(0, ROOTP); import verdicts as V
def page(w=None): return Cdp(main_page(w or ws))
def snap(name, w=None):
    c = page(w); c.call("Page.enable"); r = c.call("Page.captureScreenshot", format="png")
    (SHOTS / f"{name}.png").write_bytes(base64.b64decode(r["data"])); say("shot", name)
def pid_of(name, w=None):
    global ws
    old = ws; ws = w or ws
    try: return next((p["pane_id"] for p in records() if (p.get("custom_name") or p.get("auto_name")) == name and p.get("spawn_status") != "removed"), None)
    finally: ws = old
def ext_(tool, args): return external(B(), tool, args)
def typein(c, sel, text):
    say("focus", c.ev(f"(()=>{{const e=document.querySelector({json.dumps(sel)}); if(!e) return 'none'; e.focus(); return document.activeElement===e?'focused':'not-focused'}})()"))
    c.call("Input.insertText", text=text); time.sleep(0.4)
    for t in ("keyDown", "keyUp"):
        c.call("Input.dispatchKeyEvent", type=t, key="Enter", code="Enter", windowsVirtualKeyCode=13, nativeVirtualKeyCode=13, **({"text": "\r"} if t == "keyDown" else {}))
def wait_turn(target, t0, w, limit=90):
    while time.time() - t0 < limit:
        time.sleep(3); st = ext_("cli_get_status", {"target": target, "workspace_path": w}); la = st.get("last_activity") or {}
        if la.get("type") == "turn_complete" and la.get("age_seconds", 999) < time.time() - t0 and not st.get("busy"): return st
    return None
def stublog(): p = ROOT / "stub.log"; return p.read_text("utf-8", "replace") if p.exists() else ""
def host_js(pid, body):
    return f"""(()=>{{const host=document.querySelector('.xterm-host[data-pane-id="{pid}"]'); if(!host) return JSON.stringify({{err:'no-host'}});
      let el=host, pane=null; while(el){{ if(el.querySelector && el.querySelector('[data-testid=rich-toggle]')) {{pane=el;break}} el=el.parentElement; }}
      {body} }})()"""
JS_SETTINGS = r"""(async()=>{const sl=ms=>new Promise(f=>setTimeout(f,ms));
  let s=[...document.querySelectorAll('[title]')].find(e=>/^(Settings|設定)/.test(e.getAttribute('title'))); if(!s) return 'no-settings-button'; s.click(); await sl(1500);
  const nav=[...document.querySelectorAll('.settings-nav-item, .settings-nav-subitem, [class*=settings-nav] button, [class*=settings-nav] a')];
  let c=nav.find(e=>/^(General|一般)/i.test((e.innerText||'').trim())); if(c){c.click(); await sl(1500);}
  const r=document.querySelector('[data-testid=resource-limits]'); if(r) r.scrollIntoView(); await sl(500);
  return JSON.stringify({nav:c?c.innerText.trim():null, section:!!r, text:r?r.innerText.slice(0,600):'',
    toggles:['limit-resource-monitor-toggle','limit-resource-snapshot-toggle','limit-resource-alerts-toggle','limit-memory-reclaim-toggle','limit-memory-reclaim-idle','limit-memory-reclaim-max'].filter(k=>document.querySelector(`[data-testid=${k}]`))})})()"""
JS_CLOSE = r"""(()=>{document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));const b=[...document.querySelectorAll('button')].find(b=>/^(×|✕|Close|關閉)$/.test(b.innerText.trim()));b&&b.click();return 'closed'})()"""

if phase == "bundle":
    if WIN: cands = [os.path.expandvars(r"%LOCALAPPDATA%\Programs\Navide\resources\app.asar")]
    elif sys.platform == "darwin": cands = ["/Applications/Navide.app/Contents/Resources/app.asar"]
    else: cands = glob.glob("/opt/Navide/resources/app.asar") + glob.glob(str(ROOT / "squashfs-root/resources/app.asar"))
    a = next((p for p in cands if os.path.exists(p)), None); say("asar", a)
    raw = open(a, "rb").read() if a else b""
    keys = {"en title": "Navide Bot Commanders, a Formatted View That Works Like Terminal", "zh-TW title": "Navide bot 指揮上線、美化檢視跟終端一樣好用",
            "version 0.2.51": "0.2.51"}
    hits = {k: raw.count(v.encode("utf-8")) for k, v in keys.items()}; say("hits", hits)
    rec("What's New: bundle carries the 0.2.51 entry (en + zh-TW title)", hits["en title"] > 0 and hits["zh-TW title"] > 0, json.dumps(hits, ensure_ascii=False))
    c = page(); v = c.ev("window.agentTeam && window.agentTeam.version"); say("app version", v)
    rec("What's New: the build reports its version", bool(v), f"version={v} (dry run keeps 0.2.50; Help→What's New reopens the entry of the running version, so 0.2.51 UI waits for the final candidate)")
elif phase == "ui":
    c = page()
    tabs = json.loads(c.ev("JSON.stringify([...document.querySelectorAll('.sidebar-tabs .tab-btn')].map(b=>({tab:b.dataset.tab,title:b.getAttribute('title')})))"))
    say("tabs", tabs); ids = [t.get("tab") for t in tabs]
    rec("sidebar: Commanders tab right after Agents", "commanders" in ids and ids.index("commanders") == ids.index("agents") + 1, json.dumps(tabs, ensure_ascii=False))
    say("click commanders", c.ev("(()=>{const b=document.querySelector('.sidebar-tabs .tab-btn[data-tab=commanders]'); if(!b) return 'none'; b.click(); return 'clicked'})()")); time.sleep(2)
    cv = json.loads(c.ev("JSON.stringify({list:!!document.querySelector('[data-testid=commander-list]'),newBtn:!!document.querySelector('[data-testid=commander-new]'),unassigned:!!document.querySelector('[data-testid=commander-unassigned]'),text:(document.querySelector('[data-testid=commander-list]')||document.body).innerText.slice(0,400)})"))
    say("commanders view", cv); snap("ui-1-commanders-tab")
    rec("sidebar: Commanders view renders (list / + New commander)", cv["list"] or cv["newBtn"] or cv["unassigned"], json.dumps(cv, ensure_ascii=False)[:400])
    c.ev("(()=>{const b=document.querySelector('.sidebar-tabs .tab-btn[data-tab=agents]'); b&&b.click()})()"); time.sleep(1.5)
    say("open + menu", c.ev("(()=>{const b=document.querySelector('.ws-add:not([disabled])'); if(!b) return 'none'; b.click(); return 'clicked '+b.className})()")); time.sleep(1.5)
    m = json.loads(c.ev("JSON.stringify((()=>{const b=document.querySelector('[data-testid=add-menu-navide-bot]'); const opts=[...document.querySelectorAll('.ws-add-opt')].map(e=>e.innerText.trim().split('\\n')[0]); return {bot:b?b.innerText.trim():null, first:opts[0]||null, opts:opts.slice(0,12)}})())"))
    say("+ menu", m); snap("ui-2-add-menu")
    rec("+ menu: Navide bot entry present (first)", bool(m["bot"]), json.dumps(m, ensure_ascii=False)[:400])
    c.ev(JS_CLOSE); time.sleep(1)
    r = json.loads(c.ev("JSON.stringify((()=>{const e=document.querySelector('[data-testid=resource-level]'); return e?{text:e.innerText.trim(),title:e.getAttribute('title')}:null})())"))
    say("status bar resource-level", r)
    rec("status bar: memory pressure item", bool(r), json.dumps(r, ensure_ascii=False))
    s = json.loads(c.ev(JS_SETTINGS)); say("settings", s); snap("ui-3-resource-limits")
    rec("Settings → General → Resource limits section with its switches", s.get("section") and len(s.get("toggles", [])) >= 4, json.dumps(s, ensure_ascii=False)[:500])
    c.ev(JS_CLOSE)
elif phase == "rich":
    m1 = pid_of("m1"); c = page(); say("m1", m1)
    say("to Formatted", c.ev(host_js(m1, "const b=pane&&pane.querySelector('[data-testid=rich-toggle-rich]'); if(!b) return 'none'; b.click(); return 'clicked'"))); time.sleep(3)
    JS = host_js(m1, """const v=pane&&pane.querySelector('[data-testid=rich-view]'); if(!v) return JSON.stringify({err:'no-rich-view'});
      return JSON.stringify({turns:v.querySelectorAll('.rich-turn').length, prompts:[...v.querySelectorAll('[data-testid=rich-prompt]')].map(e=>e.innerText.slice(0,80)),
        composer:!!v.querySelector('[data-testid=rich-composer-input]'), live:!!v.querySelector('[data-testid=rich-live]'),
        liveScreen:(v.querySelector('[data-testid=rich-live-screen]')||{}).innerText||null, reload:!!v.querySelector('[data-testid=rich-reload]'),
        older:!!v.querySelector('[data-testid=rich-load-older]'), empty:!!v.querySelector('[data-testid=rich-empty]')})""")
    s0 = json.loads(c.ev(JS)); say("formatted", s0); snap("rich-1-formatted")
    rec("Formatted: input box present", s0.get("composer"), json.dumps(s0, ensure_ascii=False)[:400])
    n = secrets.token_hex(3); t0 = time.time(); L0 = len(stublog())
    sel = "[data-testid=rich-composer-input]"
    say("composer", c.ev(host_js(m1, f"const e=pane.querySelector('{sel}'); if(!e) return 'none'; e.focus(); return document.activeElement===e?'focused':'nf'")))
    c.call("Input.insertText", text=f"RICHIN-{n} reply with ok"); time.sleep(0.5)
    for t in ("keyDown", "keyUp"):
        c.call("Input.dispatchKeyEvent", type=t, key="Enter", code="Enter", windowsVirtualKeyCode=13, nativeVirtualKeyCode=13, **({"text": "\r"} if t == "keyDown" else {}))
    lives = []
    for _ in range(25):
        time.sleep(0.4); x = json.loads(c.ev(JS)); 
        if x.get("liveScreen"): lives.append(x["liveScreen"][:120])
    st = wait_turn("wm/m1", t0, ws); time.sleep(3)
    s1 = json.loads(c.ev(JS)); say("after send", s1); snap("rich-2-after-input")
    got = f"RICHIN-{n}" in stublog()[L0:]
    rec("Formatted: typing in the input box + Enter reaches the CLI", got and any(f"RICHIN-{n}" in p for p in s1.get("prompts", [])), f"stub got it={got} turn done={bool(st)} prompts={s1.get('prompts')}")
    rec("Formatted: live screen strip present (shows the terminal's status line)", s1.get("live") and (bool(lives) or bool(s1.get("liveScreen"))), f"live={s1.get('live')} samples={lives[:3]} now={s1.get('liveScreen')}")
    turns_before = s1.get("turns", 0)
    if MYPHASE == "rich": say("reload window"); c.call("Page.reload")
    st2 = {"err": "pending"}
    for _ in range(20):
        time.sleep(3); c = page(); m1 = pid_of("m1")
        JS = JS.replace(JS.split('data-pane-id="')[1].split('"')[0], m1) if m1 else JS
        st2 = json.loads(c.ev(JS)); say("after reload (as restored)", m1, st2)
        if st2.get("err") != "no-host": break
    if st2.get("err"):
        say("to Formatted again", c.ev(host_js(m1, "const b=pane&&pane.querySelector('[data-testid=rich-toggle-rich]'); if(!b) return 'none'; b.click(); return 'clicked'"))); time.sleep(4)
        st2 = json.loads(c.ev(JS)); say("formatted after reload", st2)
    snap("rich-3-after-reload")
    rec("Formatted: history read back after a window reload", st2.get("turns", 0) >= 2 and any("MACSMOKE" in p for p in st2.get("prompts", [])), f"turns before={turns_before} after={st2.get('turns')} prompts={st2.get('prompts')}")
    c.ev(host_js(m1, "const b=pane&&pane.querySelector('[data-testid=rich-toggle-terminal]'); b&&b.click(); return 'ok'"))
elif phase == "term":
    TN = "t" + secrets.token_hex(2)
    t0 = time.time(); r = ext_("cli_open_agent", {"agent": "terminal", "name": TN, "task": "", "workspace_path": ws}); say("open terminal", json.dumps(r, ensure_ascii=False)[:300])
    time.sleep(8); t1 = r.get("pane_id") or pid_of(TN); c = page(); say("t1", t1)
    typein(c, f'.xterm-host[data-pane-id="{t1}"] textarea', "echo VMTYPE-$((6*7))")
    time.sleep(3)
    rows = c.ev(f"""(()=>{{const h=document.querySelector('.xterm-host[data-pane-id="{t1}"]'); const r=h&&h.querySelector('.xterm-rows'); return r?r.innerText:'no-rows'}})()""") or ""
    if "VMTYPE-42" not in rows:
        lg = ext_("cli_read_log", {"target": "wm/" + TN, "workspace_path": ws}); rows = json.dumps(lg, ensure_ascii=False)
    say("rows", rows[-300:]); snap("term-1-typed")
    rec("Terminal pane: opens and typing runs in its shell", "VMTYPE-42" in rows, rows[-200:].replace("\n", " | "))
elif phase == "sched":
    w2 = str(ROOT / "ws2"); os.makedirs(w2, exist_ok=True); say("workspace_open", json.dumps(ext_("workspace_open", {"path": w2}), ensure_ascii=False)[:300])
    for _ in range(30):
        if main_page(w2): break
        time.sleep(1)
    cc = Cdp(main_page(w2))
    for _ in range(6): time.sleep(1.5); cc.ev("[...document.querySelectorAll('button')].find(b=>/Skip for Now/.test(b.textContent))?.click()")
    r = ext_("cli_open_agent", {"agent": "claude", "name": "s1", "task": "SCHEDPREP reply with ok", "workspace_path": w2}); say("open s1", json.dumps(r, ensure_ascii=False)[:250])
    time.sleep(20); s1 = r.get("pane_id") or pid_of("s1", w2); say("s1", s1)
    murl = pane_url(pid_of("m1")) or next(json.loads(f.read_text())["mcpServers"]["navide"]["url"] for f in (data_dir() / "plan-mcp-panes").glob("*.json") if s1 not in f.read_text()); say("caller url pane", murl.split("pane=")[1][:36])
    # A window opened seconds ago can answer window_list with no workspaces yet (or not answer): ask again until it
    # names ws2, for up to 60 s, so the precondition does not fail on that timing alone.
    wid = None; t_wl = time.time()
    while wid is None and time.time() - t_wl < 60:
        wl = mcp(murl, "window_list", {})
        for w in (wl.get("windows") or []):
            if any(w2 == (x.get("path") if isinstance(x, dict) else x) for x in (w.get("workspaces") or [])): wid = w.get("window_id") or w.get("id")
        if wid is None: time.sleep(5)
    say("window_list", json.dumps(wl, ensure_ascii=False)[:800], "after", round(time.time() - t_wl), "s")
    say("ws2 window", wid); wc = mcp(murl, "window_close", {"window_id": wid}); say("window_close", json.dumps(wc, ensure_ascii=False)[:500])
    time.sleep(5); gone = main_page(w2) is None; say("ws2 window gone", gone)
    n = secrets.token_hex(3); L0 = len(stublog())
    j = ext_("scheduler_upsert", {"job": {"name": f"vm0251-wake-{n}", "schedule": {"kind": "once", "in_ms": 60000},
        "action": {"kind": "message", "workspace": w2, "pane_id": s1, "text": f"SCHEDWAKE-{n} reply with ok"}}}); say("upsert", json.dumps(j, ensure_ascii=False)[:400])
    jid = (j.get("job") or {}).get("id"); t0 = time.time(); runs = {}
    while time.time() - t0 < 240:
        time.sleep(10); runs = ext_("scheduler_runs", {"id": jid}); rr = runs.get("runs") or []
        if rr and f"SCHEDWAKE-{n}" in stublog()[L0:]: break
    time.sleep(10)
    say("runs", json.dumps(runs, ensure_ascii=False)[:600]); back = main_page(w2) is not None
    lst = ext_("scheduler_list", {}); job = next((x for x in (lst.get("jobs") or []) if x.get("id") == jid), {}); say("job state", json.dumps(job.get("state"), ensure_ascii=False)[:500])
    got = f"SCHEDWAKE-{n}" in stublog()[L0:]
    if back: snap("sched-1-woken", w2)
    rr = runs.get("runs") or []
    rec("Scheduler: precondition — ws2 open in no window at the due time", gone, f"window_close ok={wc.get('ok')} {wc.get('error_code') or ''}")
    rec("Scheduler: once job to a pane whose workspace no window holds wakes it and sends", got and bool(rr) and rr[0].get("status") == "ok", f"stub got it={got} window back={back} run={json.dumps(rr[:1], ensure_ascii=False)[:300]}")
elif phase == "watchdog":
    # Only the build under test counts: WANT=<version> or WATCHDOG_SINCE="YYYY-MM-DD HH:MM:SS" (see verdicts.watchdog).
    lg = data_dir() / "logs" / "backend.log"; t = lg.read_text("utf-8", "replace") if lg.exists() else None
    say("log", lg, len(t or ""))
    rec_v("backend.log: no event-loop stall from the build under test", V.watchdog(t, os.environ.get("WATCHDOG_SINCE"), os.environ.get("WANT")))
print("c0251 fails", fails, flush=True); sys.exit(1 if fails else 0)
