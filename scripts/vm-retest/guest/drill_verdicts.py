# drill_verdicts.py: PASS / FAIL / SKIP rules for the continuity drill (drill.py), as pure functions of what the
# driver observed, so host/drill-scorecard.py and the unit tests can re-judge a round without a VM.
# A pane "is back" when, within LIMIT_S of the disruption (t0), it is alive, on the account the scenario expects,
# and the stub has received a request from it again (its probe, or its own continuation of the interrupted task).
import re

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
LIMIT_S = 300
DEAD = {"dead", "error", "exited", "crashed", "removed"}
# Anything shaped like a credential is cut from log excerpts, fake or not.
SECRET_RE = re.compile(r"(fake-(?:at|rt)-[0-9a-f]+|sk-[A-Za-z0-9_-]{8,}|" + re.escape("stub-" + "key-for-local-test") + r"|bearer\s+\S+|token=[^&\s\"']+)", re.I)
LOG_HINT_RE = re.compile(r"(error|fail|failover|quota|limit|switch|rescue|respawn|restore|resume|reconnect|offline|exit|crash|another account)", re.I)


def pane(ob, limit=LIMIT_S):
    """ob: {pane, alive, state, account_ok (True/False/None = not checked), back_s (seconds from t0 to the stub's first
    request from this pane after t0, or None), auto_s (same, without the probe; None = did not resume on its own)}.
    Returns (status, reason)."""
    if ob.get("missing"):
        return FAIL, "中斷後分格紀錄不見了"
    if not ob.get("alive") or (ob.get("state") or "") in DEAD:
        return FAIL, f"分格沒有在執行（狀態 {ob.get('state')}）"
    if ob.get("account_ok") is False:
        return FAIL, f"帳號不對：{ob.get('account')}（應為 {ob.get('want_account')}）"
    s = ob.get("back_s")
    if s is None:
        return FAIL, f"{limit} 秒內沒有再送出請求"
    if s > limit:
        return FAIL, f"{round(s)} 秒才接回（超過 {limit} 秒）"
    return PASS, ""


def scenario(panes, precondition=None, limit=LIMIT_S):
    """panes: list of pane observations (each already carrying 'status' from pane()). precondition: None if met,
    else the reason the scenario could not exercise the feature (SKIP). Returns (status, reason, slowest_s)."""
    if precondition:
        return SKIP, precondition, None
    if not panes:
        return SKIP, "情境開始時沒有開著的分格", None
    bad = [p for p in panes if p.get("status") == FAIL]
    times = [p["back_s"] for p in panes if p.get("back_s") is not None]
    slow = round(max(times), 1) if times else None
    if bad:
        return FAIL, f"{len(bad)}/{len(panes)} 格沒接回：" + "、".join(p["pane"] for p in bad), slow
    return PASS, f"{len(panes)}/{len(panes)} 格接回", slow


def first_run(steps, usable, limit=LIMIT_S):
    """steps: [{name, s (seconds, None if not measured), manual (the user has to do it themselves)}]. usable: the
    first pane completed a turn. Total = the measured steps only; manual steps are listed, not timed."""
    total = round(sum(s["s"] for s in steps if s.get("s") is not None and not s.get("manual")), 1)
    manual = [s["name"] for s in steps if s.get("manual")]
    if not usable:
        return FAIL, f"沒有開出能用的分格（已量 {total} 秒）", total
    if total > limit:
        return FAIL, f"{total} 秒才有能用的分格（超過 {limit} 秒）", total
    return PASS, f"量到 {total} 秒" + (f"；另有 {len(manual)} 步要使用者自理" if manual else ""), total


def redact(line):
    return SECRET_RE.sub("[redacted]", line)


def excerpt(lines, n=5, pane_hint=None):
    """The last n log lines worth reading for a failed pane: lines naming the pane first, then lines with failure
    words; credential-shaped strings cut."""
    lines = [l.rstrip() for l in lines if l and l.strip()]
    own = [l for l in lines if pane_hint and pane_hint in l and LOG_HINT_RE.search(l)][-n:]
    rest = [l for l in lines if LOG_HINT_RE.search(l) and l not in own][-(n - len(own)):] if len(own) < n else []
    return [redact(l)[:240] for l in rest + own]
