#!/usr/bin/env python3
# replay-verdicts.py <evidence dir> [hints.json]: re-judge an earlier round's rows with guest/verdicts.py, no VM.
# Reads every <dir>/collect-*/results.jsonl in file order, keeps the context a verdict needs (the pane's account
# before each switch, the request ids), and prints old -> new for every row that failed before or changes now.
# Facts a row does not carry (install path, a tour seen only in a screenshot) come from the hints file, each with
# its source. A row the new rules cannot re-judge stays as it was and says why.
import json, re, sys, pathlib
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "guest"))
import verdicts as V

def obj_after(text, key):
    i = text.find(f'"{key}": ')
    if i < 0: return None
    try: return json.JSONDecoder().raw_decode(text[i + len(key) + 4:])[0]
    except ValueError: return None

def flag(text, key):
    m = re.search(rf'"{key}": (true|false|null)', text)
    return None if not m else {"true": True, "false": False, "null": None}[m.group(1)]

def secs(hms):
    h, m, s = (int(x) for x in hms.split(":")); return h * 3600 + m * 60 + s

def backend_log(folder):
    for name in ("backend-rc.log", "backend-win.log", "backend.log"):
        if (folder / name).exists(): return (folder / name).read_text("utf-8", "replace")
    return None

def first_migration_at(folder):
    p = folder / "backend-rc.log"
    if not p.exists(): return None
    for l in p.read_text("utf-8", "replace").splitlines():
        if "login migration: " in l:
            m = re.search(r"\d\d:\d\d:\d\d", l)
            return m.group(0) if m else None
    return None

REMOVED = ("REMOVED", "phase removed: set_default and the usage badge do not interrupt a running turn by design; "
                      "settingsswitch (Settings -> Accounts -> Switch & Restart) is the d1 path")

def replay(folder, hints):
    rows = [json.loads(l) for l in (folder / "results.jsonl").read_text("utf-8").splitlines() if l.strip()]
    win = "win" in folder.name
    before, befores, menu_closed, out = None, {}, None, []
    for k, r in enumerate(rows):
        ph, item, d, at = r["phase"], r["item"], r.get("detail", ""), r["at"]
        old = r.get("status") or ("PASS" if r.get("pass") else "FAIL")
        h = hints.get(f"{folder.name}|{ph}|{at}", {})
        new = None
        if ph == "acct-pin":
            before = ((obj_after(d, "m1") or {}).get("profile_id")) or before
        elif ph == "acct-switch" and obj_after(d, "account"):
            before = obj_after(d, "account").get("profile_id")
        if ph == "post-check" and item.startswith("What's New modal shown"):
            want = re.search(r"\d+\.\d+\.\d+", item).group(0)
            new = V.whats_new(obj_after(d, "modal") or "", h.get("install"), want)
        elif ph == "post-accounts":
            m = re.search(r'"cards":\s*(\d+)', d)
            new = V.accounts_page(int(m.group(1)) if m else 0, V.tour_step(d) or h.get("tour"))
        elif ph == "acct-paneswitch" and item.startswith("b: cli_account_switch"):
            resp, acc = obj_after(d, "resp") or {}, obj_after(d, "account") or {}
            target = resp.get("profile_id")
            new = V.pane_switch(resp, before, target, acc.get("profile_id"), flag(d, "name_kept"), flag(d, "restarted"), flag(d, "resume"), win)
            if resp.get("request_id") is not None: befores[str(resp["request_id"])] = before
            before = acc.get("profile_id") or before
        elif ph == "acct-fromcheck":
            lst = obj_after(d, "rows")
            new = V.from_field(lst, befores) if lst is not None else None
        elif ph == "ui3-commander" and item.startswith("commander: after"):
            det = obj_after(d, "detail"); m = re.search(r"/ (\S+)", det or "")
            new = V.commander_follow(obj_after(d, "new"), det, m.group(1) if m else "?", h.get("old_live"))
        elif ph == "ui3-addmenu":
            if item.startswith("add menu: Navide bot card") and d == "null":
                menu_closed = secs(at)
                new = ("FAIL", "the + menu did not open (cause not recorded by that run; ui3 now logs what OPEN returned): one FAIL, the dependent items SKIP")
            elif menu_closed is not None and 0 <= secs(at) - menu_closed <= 60:
                new = ("SKIP", "the add menu did not open")
            elif item.startswith("add menu: More") and d.startswith("no More button"):
                new = ("SKIP", "no More button: every CLI is installed, nothing to reveal")
        elif ph == "acct-migrate" and "notice" not in item and old == "FAIL":
            t = first_migration_at(folder)
            if t and 0 < secs(t) - secs(at) <= 120:
                new = ("WAITS", f"judged at {at} before the backend logged the migration at {t}; migrate now waits up to MIGRATE_WAIT=120s")
        elif ph == "acct-failover":
            new = V.failover(obj_after(d, "to"), h.get("state", ""), (obj_after(d, "from") or {}).get("runs_on"))
        elif (ph == "c0251-watchdog" or ph == "acct-smoke" and item.startswith("smoke: backend.log")) and "loop_watchdog" in item:
            log = backend_log(folder)
            new = V.watchdog(log, h.get("since"), h.get("want")) if log is not None else (old, "unchanged; no backend log in this folder to re-judge")
        elif ph == "acct-delete" and "deleting" in item:
            new = V.delete_owner(h.get("resp", ""), flag(d, "gone"), obj_after(d, "owner"), obj_after(d, "live email"), "vm-a@example.invalid")
        elif ph in ("acct-interrupt", "acct-interrupt2", "acct-uiswitch"):
            new = REMOVED
        note = h.get("note", "")
        if new is None:
            later = any(x["item"] == item and x.get("pass") for x in rows[k + 1:])
            new = (old, "unchanged" + ("; a later rerun of this item in this folder passed (same build)" if old == "FAIL" and later else ""))
        if old == "FAIL" or new[0] != old:
            out.append((folder.name, at, ph, item, old, new[0], new[1], note, h.get("source", "")))
    return out

def main():
    root = pathlib.Path(sys.argv[1])
    hints = json.loads(pathlib.Path(sys.argv[2]).read_text("utf-8")) if len(sys.argv) > 2 else {}
    allrows = []
    for f in sorted(root.glob("collect-*/results.jsonl")): allrows += replay(f.parent, hints)
    for c, at, ph, item, old, new, why, note, src in allrows:
        print(f"{c:18} {at} {ph:20} {old:4} -> {new:7} {item[:70]}")
        print(f"{'':45}{why}" + (f" | note: {note}" if note else "") + (f" | source: {src}" if src else ""))
    tally = {}
    for x in allrows: tally[(x[4], x[5])] = tally.get((x[4], x[5]), 0) + 1
    print("\nold -> new:", ", ".join(f"{a}->{b} {n}" for (a, b), n in sorted(tally.items())))

if __name__ == "__main__":
    main()
