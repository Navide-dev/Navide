# ui3.py <root> <phase>: 0.2.51 third dry run, new UI items, driven over CDP in workspace wm (from macsmoke.py).
#   addmenu   new pane menu: Navide bot card, two / one column by sidebar width, search + Enter opens the first match,
#             "More" reveals missing CLIs, arrow keys move focus, Escape closes
#   role      pane header role chip: pick a role defined with role_define; its prompt reaches the CLI (stub.log)
#   commander create a commander through the bot card dialog, rebuild its pane, detail page "current pane" follows
# Results are PASS / FAIL / SKIP with a reason (verdicts.py). If the add menu does not open, that is one FAIL and the
# items that need the open menu are SKIP, not six more FAILs.
import base64, json, os, secrets, sys, time, pathlib
ROOTP, phase = sys.argv[1:3]; MYPHASE = phase
sys.argv = [sys.argv[0], ROOTP, "wm", "state"]
exec(open(ROOTP + "/lineage.py", encoding="utf-8").read().split('if phase == "setup":')[0])
phase = MYPHASE; PHASE = "ui3-" + phase
sys.path.insert(0, ROOTP); import verdicts as V
def page(): return Cdp(main_page(ws))
def snap(name):
    c = page(); c.call("Page.enable"); (SHOTS / f"{name}.png").write_bytes(base64.b64decode(c.call("Page.captureScreenshot", format="png")["data"])); say("shot", name)
def live(): return [p for p in records() if p.get("spawn_status") != "removed"]
def pname(p): return p.get("custom_name") or p.get("auto_name")
def wait_for(fn, limit=60, every=2):
    t0 = time.time()
    while time.time() - t0 < limit:
        v = fn()
        if v: return v
        time.sleep(every)
    return None
KEYS = {"ArrowRight": 39, "ArrowLeft": 37, "ArrowDown": 40, "ArrowUp": 38, "Enter": 13, "Escape": 27, "Home": 36, "End": 35}
def key(c, k):
    p = dict(key=k, code=k, windowsVirtualKeyCode=KEYS[k], nativeVirtualKeyCode=KEYS[k])
    c.call("Input.dispatchKeyEvent", type="rawKeyDown" if k != "Enter" else "keyDown", **p, **({"text": "\r"} if k == "Enter" else {}))
    c.call("Input.dispatchKeyEvent", type="keyUp", **p); time.sleep(0.4)
ACTIVE = "(()=>{const e=document.activeElement; if(!e) return null; return (e.className||'')+'|'+(e.dataset.agent||e.dataset.testid||'')+'|'+(e.innerText||e.value||'').trim().slice(0,30)})()"
OPEN = """(async()=>{const sl=ms=>new Promise(f=>setTimeout(f,ms));
  if(document.querySelector('.ws-add-menu')) return 'already';
  const b=document.querySelector('.ws-add'); if(!b) return 'no-plus'; b.click(); await sl(600);
  return document.querySelector('.ws-add-menu')?'open':'not-open'})()"""
INFO = """(()=>{const m=document.querySelector('.ws-add-menu'); if(!m) return null; const g=m.querySelector('.ws-add-grid');
  const sb=document.querySelector('.sidebar');
  return {sidebarW: sb?Math.round(sb.getBoundingClientRect().width):null, menuW: Math.round(m.getBoundingClientRect().width),
    bot: !!m.querySelector('[data-testid="add-menu-navide-bot"]'), botText: (m.querySelector('[data-testid="add-menu-navide-bot"]')||{}).innerText,
    two: !!(g&&g.classList.contains('ws-add-grid--two')), cols: g?getComputedStyle(g).gridTemplateColumns:null,
    tiles: [...m.querySelectorAll('.ws-add-tile')].map(t=>t.dataset.agent+(t.classList.contains('missing')?'(missing)':'')),
    more: (m.querySelector('.ws-add-missing-toggle')||{}).innerText||null, search: !!m.querySelector('.ws-add-search-in')}})()"""

if phase == "addmenu":
    c = page()
    opened = c.ev(OPEN); say("open", opened); i0 = c.ev(INFO); say("menu", json.dumps(i0, ensure_ascii=False)); snap("ui3-addmenu-open")
    if not i0:
        rec("add menu: the + button opens it", False, f"open={opened} focus={c.ev(ACTIVE)}")
        for it in ["add menu: Navide bot card is in the new pane menu", "add menu: search box present and focused on open", "add menu: arrow keys move focus between search, bot card and tiles", "add menu: More reveals the not-installed CLIs", "add menu: Escape closes it", "add menu: two columns on a wide sidebar, one column on a narrow one", "add menu: typing 'claude' then Enter opens a Claude pane (first match)"]:
            rec(it, None, "", "the add menu did not open")
    else:
        rec("add menu: Navide bot card is in the new pane menu", bool(i0 and i0["bot"]), json.dumps(i0, ensure_ascii=False)[:500])
        rec("add menu: search box present and focused on open", bool(i0 and i0["search"]) and "ws-add-search-in" in (c.ev(ACTIVE) or ""), c.ev(ACTIVE) or "")
        # arrow keys: from the search box Down goes to the grid; Right moves within the row; Up comes back
        trail = [c.ev(ACTIVE)]
        for k in ("ArrowDown", "ArrowDown", "ArrowRight", "ArrowLeft", "ArrowUp"):
            key(c, k); trail.append(k + " -> " + str(c.ev(ACTIVE)))
        say("keys", trail); snap("ui3-addmenu-keys")
        moved = len({t.split(" -> ")[-1] for t in trail}) >= 3
        rec("add menu: arrow keys move focus between search, bot card and tiles", moved, json.dumps(trail, ensure_ascii=False)[:700])
        # More
        if i0 and i0["more"]:
            r = c.ev("(async()=>{const b=document.querySelector('.ws-add-missing-toggle'); b.click(); await new Promise(f=>setTimeout(f,500)); return {exp:b.getAttribute('aria-expanded'), missing:document.querySelectorAll('.ws-add-tile.missing').length, label:b.innerText.trim()}})()")
            snap("ui3-addmenu-more"); rec("add menu: More reveals the not-installed CLIs", bool(r and r.get("missing")), json.dumps({"before": i0["more"], "after": r}, ensure_ascii=False))
        else:
            rec("add menu: More reveals the not-installed CLIs", None, json.dumps(i0, ensure_ascii=False)[:300], "no More button: every CLI is installed, nothing to reveal")
        key(c, "Escape"); time.sleep(0.5); gone = not c.ev("!!document.querySelector('.ws-add-menu')")
        rec("add menu: Escape closes it", gone, "")
        # layout: two columns at the current width, one column when the sidebar is narrower than 316px
        w0 = i0["sidebarW"] if i0 else None
        c.ev("(()=>{const s=document.querySelector('.sidebar'); s.dataset.vmrtW=s.style.width; s.style.width='280px'; s.style.minWidth='280px'; s.style.maxWidth='280px'})()"); time.sleep(0.5)
        c.ev(OPEN); i1 = c.ev(INFO); snap("ui3-addmenu-narrow"); key(c, "Escape")
        c.ev("(()=>{const s=document.querySelector('.sidebar'); s.style.width=s.dataset.vmrtW||''; s.style.minWidth=''; s.style.maxWidth=''})()"); time.sleep(0.5)
        if w0 is not None and w0 < 316:
            c.ev("(()=>{const s=document.querySelector('.sidebar'); s.style.width='380px'; s.style.minWidth='380px'; s.style.maxWidth='380px'})()"); time.sleep(0.5)
            c.ev(OPEN); i0 = c.ev(INFO); snap("ui3-addmenu-wide"); key(c, "Escape")
            c.ev("(()=>{const s=document.querySelector('.sidebar'); s.style.width=''; s.style.minWidth=''; s.style.maxWidth=''})()")
        rec("add menu: two columns on a wide sidebar, one column on a narrow one", bool(i0 and i0["two"]) and bool(i1) and not i1["two"],
            json.dumps({"wide": {k: i0.get(k) for k in ("sidebarW", "menuW", "two", "cols")} if i0 else None, "narrow": {k: i1.get(k) for k in ("sidebarW", "menuW", "two", "cols")} if i1 else None}))
        # search + Enter opens the first match
        n0 = {p["pane_id"] for p in live()}
        c.ev(OPEN); time.sleep(0.4); c.ev("document.querySelector('.ws-add-search-in').focus()")
        c.call("Input.insertText", text="claude"); time.sleep(0.6)
        first = c.ev("(()=>{const t=document.querySelector('.ws-add-menu .ws-add-tile'); return t?t.dataset.agent:null})()")
        key(c, "Enter")
        new = wait_for(lambda: [p for p in live() if p["pane_id"] not in n0], 30)
        snap("ui3-addmenu-search-enter"); say("new", [(pname(p), p.get("agent")) for p in (new or [])])
        rec("add menu: typing 'claude' then Enter opens a Claude pane (first match)", first == "claude" and bool(new) and any(p.get("agent") == "claude" for p in new),
            json.dumps({"first": first, "new": [(pname(p), p.get("agent")) for p in (new or [])]}, ensure_ascii=False))
        for p in new or []:
            say("close", json.dumps(external(B(), "cli_close_agent", {"target": f"wm/{pname(p)}", "workspace_path": ws}), ensure_ascii=False)[:120])

elif phase == "role":
    n = secrets.token_hex(3); marker = f"rolemark-{n}"
    r = external(B(), "role_define", {"op": "upsert", "key": "vmrt", "label": "VMRT", "one_line": "VM retest role", "system_prompt": f"{marker} you are a VM retest role, reply ok"})
    say("role_define", json.dumps(r, ensure_ascii=False)[:300])
    m1 = next((p["pane_id"] for p in live() if pname(p) == "m1"), None); c = page()
    L0 = (ROOT / "stub.log").stat().st_size
    js = """(async()=>{const sl=ms=>new Promise(f=>setTimeout(f,ms));
      const host=document.querySelector('.xterm-host[data-pane-id="%s"]'); let el=host; while(el&&!el.querySelector('[data-testid="role-chip"]')) el=el.parentElement;
      const chip=el&&el.querySelector('[data-testid="role-chip"]'); if(!chip) return 'no-chip';
      const before=chip.innerText.trim(); chip.click(); await sl(700);
      const menu=document.querySelector('[data-testid="role-menu"]'); if(!menu) return 'no-menu '+before;
      const items=[...menu.querySelectorAll('.role-menu-item')].map(b=>b.dataset.roleKey);
      const it=menu.querySelector('.role-menu-item[data-role-key="vmrt"]'); if(!it) return 'no-item '+JSON.stringify(items);
      it.click(); await sl(1500); return {before, after: chip.innerText.trim(), items}})()""" % m1
    out = c.ev(js); say("chip", json.dumps(out, ensure_ascii=False)); snap("ui3-role-picked")
    got = wait_for(lambda: marker in (ROOT / "stub.log").read_bytes()[L0:].decode("utf-8", "replace"), 60, 3)
    rec_role = next((p.get("role") or p.get("role_key") for p in live() if p["pane_id"] == m1), None)
    snap("ui3-role-after")
    rec("role chip: picking a role shows it on the pane header", isinstance(out, dict) and "VMRT" in out.get("after", ""), json.dumps(out, ensure_ascii=False)[:400])
    rec("role chip: the role's prompt reaches the CLI (stub API received it)", bool(got), json.dumps({"stub_has_marker": bool(got), "record_role": rec_role}))

elif phase == "commander":
    c = page(); name = os.environ.get("NAME") or "cmdr" + secrets.token_hex(2); n0 = {p["pane_id"] for p in live()}
    TAB = "(()=>{const b=document.querySelector('.sidebar-tabs .tab-btn[data-tab=\"%s\"]'); if(b) b.click(); return !!b})()"
    say("agents tab", c.ev(TAB % "agents")); time.sleep(1); key(c, "Escape")
    if not os.environ.get("NAME"): say("open", c.ev(OPEN))
    js = """(async()=>{const sl=ms=>new Promise(f=>setTimeout(f,ms)); const set=(el,v)=>{const p=Object.getPrototypeOf(el); Object.getOwnPropertyDescriptor(p,'value').set.call(el,v); el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true}))};
      const bot=document.querySelector('[data-testid="add-menu-navide-bot"]'); if(!bot) return 'no-bot'; bot.click(); await sl(1200);
      const d=document.querySelector('[data-testid="commander-create"]'); if(!d) return 'no-dialog';
      set(d.querySelector('[data-testid="commander-create-name"]'), '%s');
      const duty=d.querySelector('[data-testid="commander-create-duty"]'); if(duty) set(duty, 'VM retest commander');
      const cli=d.querySelector('[data-testid="commander-create-cli"]'); if(cli && [...cli.options].some(o=>o.value==='claude')) set(cli,'claude');
      const info={pane:(d.querySelector('[data-testid="commander-create-pane"]')||{}).value, cli:cli&&cli.value, ws:(d.querySelector('[data-testid="commander-create-workspace"]')||{}).value};
      await sl(300); d.querySelector('[data-testid="commander-create-submit"]').click(); return info})()""" % name
    if not os.environ.get("NAME"): say("create", json.dumps(c.ev(js), ensure_ascii=False))
    body = wait_for(lambda: next((p for p in live() if pname(p) == name), None), 90, 3); say("body pane", body and body["pane_id"])
    DETAIL = """(()=>{const d=document.querySelector('[data-testid="commander-detail"]'); if(!d) return null;
      const dt=[...d.querySelectorAll('dl.cd-kv dt')].find(x=>/目前分格|Current pane|Body/i.test(x.innerText)); return dt&&dt.nextElementSibling?dt.nextElementSibling.innerText.trim():'no-dt'})()"""
    d0 = wait_for(lambda: (lambda v: v if v and v not in ("no-dt",) and "沒有" not in v and "None" not in v else None)(c.ev(DETAIL)), 60, 3)
    snap("ui3-commander-created"); say("detail before", d0)
    cg = external(B(), "commander_list", {}); say("commander_list", json.dumps(cg, ensure_ascii=False)[:500])
    rec_v("commander: created through the bot card; detail page shows its pane", V.commander_created(bool(os.environ.get("NAME")), body, d0, name),
          json.dumps({"pane": body and body["pane_id"], "detail": d0}, ensure_ascii=False))
    if body:
        say("send", json.dumps(external(B(), "cli_send", {"to": f"wm/{name}", "text": "first turn please reply", "workspace_path": ws}), ensure_ascii=False)[:150])
        wait_for(lambda: (external(B(), "cli_get_status", {"target": f"wm/{name}", "workspace_path": ws}).get("last_activity") or {}).get("type") == "turn_complete", 90, 4); time.sleep(4)
        old = body["pane_id"]; t0 = time.time()
        say("conv pane", c.ev("(()=>{const b=[...document.querySelectorAll('[data-testid=commander-detail] button')].find(b=>/Open conversation pane|開啟對話分格|對話分格/.test(b.innerText)); if(b){b.click(); return b.innerText} return null})()")); time.sleep(2)
        rb = c.ev("""(()=>{const host=document.querySelector('.xterm-host[data-pane-id="%s"]'); let el=host; while(el&&!el.querySelector('.rebuild-btn')) el=el.parentElement;
          const b=el&&el.querySelector('.rebuild-btn'); if(!b) return 'no-rebuild-btn'; b.click(); return 'clicked '+(b.title||b.innerText)})()""" % old)
        say("rebuild", rb); time.sleep(2)
        conf = c.ev("(()=>{const b=[...document.querySelectorAll('.modal button.primary, .modal .card button.primary')][0]; if(!b) return null; const t=b.innerText.trim(); b.click(); return t})()"); say("confirm", conf)
        newp = wait_for(lambda: next((p for p in live() if pname(p) == name and p["pane_id"] != old), None), 90, 3)
        say("new pane", newp and newp["pane_id"]); time.sleep(6)
        say("commanders tab", c.ev(TAB % "commanders")); time.sleep(1)
        c.ev("(()=>{const r=[...document.querySelectorAll('.cmd-row')].find(r=>r.innerText.includes('%s')); if(r) r.click()})()" % name); time.sleep(2)
        d1 = c.ev(DETAIL); snap("ui3-commander-after-rebuild")
        cl = external(B(), "commander_list", {}); say("commander_list after", json.dumps(cl, ensure_ascii=False)[:700])
        old_live = any(p["pane_id"] == old for p in live())
        rec_v("commander: after its pane is rebuilt the commander follows the new pane (detail 'current pane' correct, not unbound)",
              V.commander_follow(newp and newp["pane_id"], d1, name, old_live),
              json.dumps({"old": old, "new": newp and newp["pane_id"], "old_live": old_live, "detail": d1, "rebuild": rb, "confirm": conf, "took_s": round(time.time() - t0, 1)}, ensure_ascii=False))
