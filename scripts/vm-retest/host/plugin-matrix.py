#!/usr/bin/env python3
# plugin-matrix.py <plugin-results.jsonl ...> [--out <prefix>]
#   The capability x platform table of the plugin acceptance round (guest/plugin_accept.py writes one jsonl per
#   platform). Writes <prefix>.md and <prefix>.json when --out is given, and prints the Markdown either way.
#
#   A cell is the worst status of that capability's items on that platform, followed by the counts:
#     FAIL > PENDING > MANUAL > SKIP > PASS, e.g. "FAIL (PASS 6, FAIL 1, MANUAL 1)".
#   A later line for the same (platform, cap, probe, item) replaces an earlier one, so a rerun phase counts once.
import json, sys

ORDER = ["FAIL", "PENDING", "MANUAL", "SKIP", "PASS"]
CAPS = ["install", "setup", "C1", "C5", "C5-mac", "C2", "C3", "C7", "G6", "G7", "G8", "P6", "P1", "G4", "P4", "official", "driver"]
PLATFORMS = ["macos", "linux", "windows"]


def load(paths):
    latest = {}
    for path in paths:
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                r = json.loads(line)
                latest[(r["platform"], r["cap"], r["probe"], r["item"])] = r
    return list(latest.values())


def cell(rows):
    if not rows:
        return {"status": "", "counts": {}}
    counts = {s: sum(r["status"] == s for r in rows) for s in ORDER if any(r["status"] == s for r in rows)}
    worst = next(s for s in ORDER if s in counts)
    return {"status": worst, "counts": counts}


def matrix(rows):
    caps = [c for c in CAPS if any(r["cap"] == c for r in rows)] + sorted({r["cap"] for r in rows} - set(CAPS))
    plats = [p for p in PLATFORMS if any(r["platform"] == p for r in rows)] + sorted({r["platform"] for r in rows} - set(PLATFORMS))
    table = {c: {p: cell([r for r in rows if r["cap"] == c and r["platform"] == p]) for p in plats} for c in caps}
    return caps, plats, table


def fmt(c):
    if not c["status"]:
        return "—"
    return c["status"] + " (" + ", ".join(f"{s} {n}" for s, n in c["counts"].items()) + ")"


def markdown(rows):
    caps, plats, table = matrix(rows)
    out = ["| Capability | " + " | ".join(plats) + " |", "|---|" + "---|" * len(plats)]
    out += ["| " + c + " | " + " | ".join(fmt(table[c][p]) for p in plats) + " |" for c in caps]
    bad = sorted((r for r in rows if r["status"] != "PASS"), key=lambda r: (ORDER.index(r["status"]), r["cap"], r["platform"]))
    if bad:
        out += ["", "| Status | Platform | Capability | Probe | Item | Reason |", "|---|---|---|---|---|---|"]
        out += [f"| {r['status']} | {r['platform']} | {r['cap']} | {r['probe']} | {r['item']} | {str(r.get('reason', '')).replace('|', '/')[:160]} |" for r in bad]
    return "\n".join(out) + "\n"


def main(argv):
    out = None
    if "--out" in argv:
        i = argv.index("--out"); out = argv[i + 1]; argv = argv[:i] + argv[i + 2:]
    if not argv:
        print(__doc__ or "usage: plugin-matrix.py <plugin-results.jsonl ...> [--out <prefix>]", file=sys.stderr)
        return 2
    rows = load(argv)
    md = markdown(rows)
    print(md)
    if out:
        caps, plats, table = matrix(rows)
        with open(out + ".md", "w", encoding="utf-8") as f:
            f.write(md)
        with open(out + ".json", "w", encoding="utf-8") as f:
            json.dump({"platforms": plats, "capabilities": caps, "table": table, "rows": rows}, f, ensure_ascii=False, indent=1)
    return 1 if any(r["status"] == "FAIL" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
