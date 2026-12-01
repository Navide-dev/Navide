# post.py <root> <phase>: post-release smoke of the published 0.2.51 build (runs after macsmoke.py made workspace wm + m1).
#   check     version (preload + sidebar), What's New modal (shown? which version?), close it with a mouse click
#   accounts  Settings -> Accounts opens (cards listed)
#   update    (on 0.2.50) Settings -> Updates -> Check -> Download -> Restart to Install, all by mouse
# env: INSTALL=fresh|update (which path this round is: a fresh install never shows What's New, by design),
#      WANT=<version under test> (default 0.2.51), TAG=<screenshot suffix>
import base64, json, os, sys, time
ROOTP, MYPHASE = sys.argv[1:3]
sys.argv = [sys.argv[0], ROOTP, "wm", "state"]
exec(open(ROOTP + "/lineage.py", encoding="utf-8").read().split('if phase == "setup":')[0])
PHASE = "post-" + MYPHASE
sys.path.insert(0, ROOTP); import verdicts as V
WANT = os.environ.get("WANT", "0.2.51"); INSTALL = os.environ.get("INSTALL")
def say(*a): print(time.strftime("%H:%M:%S"), *a, flush=True)
def pg():
    t = main_page(ws) or main_page()
    return Cdp(t)
def snap(c, name):
    c.call("Page.enable"); (SHOTS / f"{name}.png").write_bytes(base64.b64decode(c.call("Page.captureScreenshot", format="png")["data"])); say("shot", name)
def center(c, js):
    r = c.ev("(()=>{const e=(%s); if(!e) return null; e.scrollIntoView({block:'center'}); const b=e.getBoundingClientRect(); return JSON.stringify({x:b.x+b.width/2,y:b.y+b.height/2,t:(e.innerText||e.getAttribute('title')||'').trim().slice(0,60)})})()" % js)
    return json.loads(r) if r else None
def click(c, js, label):
    p = center(c, js)
    if not p: say("click-miss", label); return None
    for ty in ("mousePressed", "mouseReleased"): c.call("Input.dispatchMouseEvent", type=ty, x=p["x"], y=p["y"], button="left", clickCount=1)
    say("click", label, p["t"]); return p
def wait(fn, limit, step=2):
    t0 = time.time()
    while time.time() - t0 < limit:
        v = fn()
        if v: return v
        time.sleep(step)
    return None
BTN = lambda rx: "[...document.querySelectorAll('button')].find(b=>/%s/.test((b.innerText||'').trim()) && b.offsetParent)" % rx
SETTINGS = "[...document.querySelectorAll('[title]')].find(e=>/^(Settings|設定)/.test(e.getAttribute('title')) && e.offsetParent)"
NAV = lambda rx: "[...document.querySelectorAll('.settings-nav-item, .settings-nav-subitem, [class*=settings-nav] button, [class*=settings-nav] a')].find(e=>/%s/i.test((e.innerText||'').trim()))" % rx

c = pg()
if MYPHASE == "check":
    v = c.ev("window.agentTeam && window.agentTeam.version"); side = c.ev("(document.body.innerText.match(/v0\\.2\\.\\d+/)||[])[0]||null")
    rec(f"version: preload reports {WANT}", v == WANT, f"preload={v} sidebar={side}")
    wn = wait(lambda: c.ev("(()=>{const m=[...document.querySelectorAll('.modal')].find(e=>/What.s New · v|新版更新 · v/.test(e.innerText||'')); return m? m.innerText.slice(0,400):null})()"), 20)
    say("whatsnew", json.dumps(wn, ensure_ascii=False))
    snap(c, f"post-whatsnew-{os.environ.get('TAG','x')}")
    seen = c.ev("(()=>{try{return JSON.stringify(Object.keys(localStorage).filter(k=>/whatsNew/i.test(k)).map(k=>[k,localStorage.getItem(k)]))}catch(e){return String(e)}})()")
    say("lastSeen", seen)
    rec_v(f"What's New modal shown with the {WANT} entry (update) / not shown (fresh install)", V.whats_new(wn or "", INSTALL, WANT),
          json.dumps({"install": INSTALL, "modal": (wn or "")[:300], "lastSeen": seen}, ensure_ascii=False))
    if wn: click(c, "document.querySelector('[data-testid=whats-new-not-now]') || " + BTN("^(Got It|知道了|了解)"), "whats-new close"); time.sleep(1)
elif MYPHASE == "accounts":
    c.ev("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))")
    click(c, SETTINGS, "settings"); time.sleep(2)
    click(c, NAV("^(Accounts|帳號)"), "accounts nav"); time.sleep(3)
    info = c.ev("JSON.stringify({cards: document.querySelectorAll('.cli-card').length, text: (document.querySelector('.s-body:not([style*=\"display: none\"])')||document.body).innerText.slice(0,300)})")
    say("accounts", info); snap(c, f"post-accounts-{os.environ.get('TAG','x')}")
    d = json.loads(info); d["tour"] = V.tour_step(c.ev("document.body.innerText"))
    rec_v("Settings -> Accounts opens and lists account cards", V.accounts_page(d["cards"], d["tour"]), json.dumps(d, ensure_ascii=False)[:400])
    click(c, BTN("^(Close|關閉|×|✕)$"), "close settings")
elif MYPHASE == "update":
    say("version before", c.ev("window.agentTeam.version"))
    click(c, SETTINGS, "settings"); time.sleep(2)
    click(c, NAV("^(Updates|更新)"), "updates nav"); time.sleep(2)
    click(c, BTN("^(Check for Updates|檢查更新)"), "check")
    st = wait(lambda: c.ev("(()=>{const t=document.body.innerText; const m=t.match(/(A new version is available: v[0-9.]+|Downloading update[^\\n]*|Update downloaded[^\\n]*|You're on the latest version\\.|Update check failed[^\\n]*)/); return m?m[0]:null})()"), 90)
    say("after check", st)
    if st and st.startswith("A new version"):
        click(c, BTN("^(Download|下載)$"), "download")
    ready = wait(lambda: center(c, BTN("^(Restart to Install|重新啟動以安裝)")), 600, 5)
    say("download ready", bool(ready), c.ev("(document.body.innerText.match(/(Update downloaded[^\\n]*|Downloading update[^\\n]*)/)||[])[0]||null"))
    snap(c, "post-update-ready")
    rec(f"auto update: the old build finds, downloads and offers to install {WANT}", bool(ready) and WANT in (st or ""), f"check={st} ready={bool(ready)}")
    if ready:
        say("install clicked at", time.strftime("%H:%M:%S")); click(c, BTN("^(Restart to Install|重新啟動以安裝)"), "restart to install")
elif MYPHASE == "aftertour":
    t0 = time.time()
    tour = wait(lambda: c.ev("(()=>{const m=document.body.innerText.match(/STEP \\d+ OF \\d+[^\\n]*\\n[^\\n]*/i); return m?m[0]:null})()"), 90, 1)
    say("tour bubble", json.dumps(tour, ensure_ascii=False), "after", round(time.time() - t0, 1))
    wn0 = bool(c.ev("(()=>{const m=[...document.querySelectorAll('.modal')].find(e=>/What.s New · v|新版更新 · v/.test(e.innerText||'')); return m? m.innerText.slice(0,400):null})()")); say("whatsnew while tour", wn0)
    if tour:
        snap(c, "post-tour-before-skip"); click(c, BTN("^(Skip Tour|略過導覽|跳過導覽)"), "skip tour")
    t1 = time.time()
    wn = wait(lambda: c.ev("(()=>{const m=[...document.querySelectorAll('.modal')].find(e=>/What.s New · v|新版更新 · v/.test(e.innerText||'')); return m? m.innerText.slice(0,400):null})()"), 60, 1)
    say("whatsnew after skip", round(time.time() - t1, 1), json.dumps(wn, ensure_ascii=False))
    snap(c, "post-whatsnew-after-tour")
    rec(f"What's New (after the welcome tour is skipped) shows the {WANT} entry", bool(wn) and f"v{WANT}" in (wn or ""), json.dumps({"tour": tour, "whatsnew_during_tour": wn0, "modal": (wn or "")[:300]}, ensure_ascii=False))
    if wn: click(c, "document.querySelector('[data-testid=whats-new-not-now]') || " + BTN("^(Got It|知道了|了解)"), "whats-new close"); time.sleep(1)
