#!/usr/bin/env python3
# drill-scorecard.py <evidence dir> [version] [note] [expected]: the continuity drill's report card from <dir>/drill.jsonl (written by
# guest/drill.py). Re-judges every row with the current guest/drill_verdicts.py rules, then writes beside it:
#   scorecard.html  a fragment for the release report's Validation section: one status line per scenario, then a
#                   <details> table (scenario / result / slowest pane back / failed panes / log excerpt)
#   scorecard.md    the same as Markdown, for Telegram or a branch report
#   scorecard.json  the rows, plus "blocks": a kpi and a bars block ready for plan_set_block
# expected: comma list of the scenarios this round had to run (default: all of drill_verdicts.ALL). One that left no
# result is listed as missing. Exit 0 only when every scenario passed: failed, skipped and missing all exit 1.
# Runs anywhere (no VM). Names, seconds and redacted log lines only.
import html, json, pathlib, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "guest"))
import drill_verdicts as V

ICON = {V.PASS: "✅", V.FAIL: "❌", V.SKIP: "⏭", V.MISSING: "❓"}
LABEL = {V.PASS: "通過", V.FAIL: "失敗", V.SKIP: "略過", V.MISSING: "缺項"}


def rejudge(row):
    if row.get("scenario") == "S7":
        st, why, total = V.first_run(row.get("steps", []), row.get("usable", False), row.get("limit", V.LIMIT_S))
        return {**row, "status": st, "reason": why, "total_s": total}
    panes = []
    for p in row.get("panes", []):
        st, why = V.pane(p, row.get("limit", V.LIMIT_S))
        panes.append({**p, "status": st, "reason": why})
    st, why, slow = V.scenario(panes, row.get("precondition"), row.get("limit", V.LIMIT_S))
    if row.get("fail") and not row.get("precondition"):
        st, why = V.FAIL, row["fail"]
    if row.get("driver_error"):
        st, why = V.FAIL, row.get("reason", "driver error")
    return {**row, "panes": panes, "status": st, "reason": why, "slowest_s": slow}


def secs(v):
    return "—" if v is None else f"{v:g} 秒"


def summary_line(r):
    if r["scenario"] == "S7":
        return f"{ICON[r['status']]} {r['scenario']} {r['title']}：{LABEL[r['status']]}，自動量到 {secs(r.get('total_s'))}"
    ps = r.get("panes", []); failed = [p["pane"] for p in ps if p["status"] == V.FAIL]
    auto = sum(p.get("auto_s") is not None for p in ps)
    tail = (f"，自己接回 {auto}/{len(ps)} 格" if ps and not any(p.get("rule") for p in ps) else "") + (f"，失敗分格 {'、'.join(failed)}" if failed else "")
    if r["status"] in (V.SKIP, V.MISSING):
        return f"{ICON[r['status']]} {r['scenario']} {r['title']}：{LABEL[r['status']]}（{r.get('reason', '')}）"
    return f"{ICON[r['status']]} {r['scenario']} {r['title']}：{LABEL[r['status']]}，最慢接回 {secs(r.get('slowest_s'))}{tail}"


def label(p):
    return p["pane"] + (f"（{p['role']}）" if p.get("role") else "")


def failed_detail(r):
    if r["scenario"] == "S7":
        out = [f"{s['name']}：{'使用者自理' if s.get('manual') else secs(s.get('s'))}" for s in r.get("steps", [])]
        return out
    out = [r["note"]] if r.get("note") else []
    for p in r.get("panes", []):
        if p["status"] != V.FAIL and p.get("rule"):
            out.append(f"{label(p)}：符合預期（{p.get('note', '')}）")
            continue
        if p["status"] != V.FAIL:
            how = "自己接回" if p.get("auto_s") is not None else "送探測訊息後接回"
            out.append(f"{label(p)}：{secs(p.get('back_s'))}（{how}）")
            continue
        out.append(f"{label(p)}：{p['reason']}" + (f"（{p['note']}）" if p.get("note") else ""))
        out += [f"  {V.redact(l)}" for l in p.get("log", [])]
    if r["status"] in (V.SKIP, V.MISSING) or r.get("fail") or (r["status"] == V.FAIL and not r.get("panes")):
        out.append(r.get("reason", ""))
    return out


def main():
    d = pathlib.Path(sys.argv[1]); ver = sys.argv[2] if len(sys.argv) > 2 else ""; note = sys.argv[3] if len(sys.argv) > 3 else ""
    expected = [x for x in sys.argv[4].upper().split(",") if x] if len(sys.argv) > 4 and sys.argv[4] else V.ALL
    f = d / "drill.jsonl"
    rows = V.complete([rejudge(json.loads(l)) for l in f.read_text("utf-8").splitlines() if l.strip()] if f.exists() else [], expected)
    rows.sort(key=lambda r: r["scenario"])
    n_pass = sum(r["status"] == V.PASS for r in rows)
    head = f"斷線演習成績單{(' v' + ver) if ver else ''}：{n_pass}/{len(rows)} 通過（接回門檻 {V.LIMIT_S // 60} 分鐘，S9 為卡死後 {V.HUNG_LIMIT_S // 60} 分鐘）"

    h = [f'<div class="drill-scorecard"><p><strong>{html.escape(head)}</strong>' + (f"<br><small>{html.escape(note)}</small>" if note else "") + "</p><ul>"]
    h += [f"<li>{html.escape(summary_line(r))}</li>" for r in rows]
    h.append("</ul><details><summary>逐情境明細</summary><table><thead><tr><th>情境</th><th>結果</th>"
             "<th>最慢接回／總時間</th><th>失敗分格與 log 摘要</th></tr></thead><tbody>")
    for r in rows:
        t = r.get("total_s") if r["scenario"] == "S7" else r.get("slowest_s")
        det = "<br>".join(html.escape(x) for x in failed_detail(r)) or "—"
        h.append(f"<tr><td>{html.escape(r['scenario'] + ' ' + r['title'])}</td><td>{ICON[r['status']]} {LABEL[r['status']]}</td>"
                 f"<td>{secs(t)}</td><td><small>{det}</small></td></tr>")
    h.append("</tbody></table></details></div>")
    (d / "scorecard.html").write_text("\n".join(h) + "\n", "utf-8")

    m = [f"**{head}**"] + ([note] if note else []) + [""] + [f"- {summary_line(r)}" for r in rows]
    for r in rows:
        det = failed_detail(r)
        if (det and r["status"] != V.PASS) or r["scenario"] == "S7":
            m += ["", f"{r['scenario']} {r['title']}", "```"] + det + ["```"]
    (d / "scorecard.md").write_text("\n".join(m) + "\n", "utf-8")

    blocks = [
        {"id": "drill-kpi", "type": "kpi", "section": "evidence",
         "items": [{"label": "斷線演習通過", "value": f"{n_pass}/{len(rows)}"}]},
        {"id": "drill-bars", "type": "bars", "section": "evidence", "title": "各情境最慢接回（秒）",
         "items": [{"label": f"{r['scenario']} {r['title']}",
                    "value": (r.get("total_s") if r["scenario"] == "S7" else r.get("slowest_s")) or 0} for r in rows]},
    ]
    (d / "scorecard.json").write_text(json.dumps({"head": head, "note": note, "rows": rows, "blocks": blocks}, ensure_ascii=False, indent=1), "utf-8")
    print(head)
    for r in rows:
        print(" ", summary_line(r))
    return V.exit_code(rows)


if __name__ == "__main__":
    sys.exit(main())
