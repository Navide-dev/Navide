# drill_verdicts.py: PASS / FAIL / SKIP rules for the continuity drill (drill.py), as pure functions of what the
# driver observed, so host/drill-scorecard.py and the unit tests can re-judge a round without a VM.
# A pane "is back" when, within LIMIT_S of the disruption (t0), it is alive, on the account the scenario expects,
# and the stub has received a request from it again (its probe, or its own continuation of the interrupted task).
import re

PASS, FAIL, SKIP, MISSING = "PASS", "FAIL", "SKIP", "MISSING"
LIMIT_S = 300
QUIET_S = 1200        # the product's own threshold (PANE_STUCK_AFTER_MS): no pane may be reopened before it
HUNG_LIMIT_S = 1800   # S9: a hung CLI is reopened and answering this long after it hung
KEEP_WATCH_S = 1560   # S9: how long the panes that must be left alone are watched (threshold + every wait of the watch)
ALL = ["S1", "S2", "S3A", "S3B", "S4", "S5", "S6", "S7", "S8", "S9"]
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
    if ob.get("rule"):
        return (hung if ob["rule"] == "hung" else kept)(ob)
    if ob.get("account_ok") is False:
        return FAIL, f"帳號不對：{ob.get('account')}（應為 {ob.get('want_account')}）"
    if ob.get("login_errors"):  # the turn ended, in "Login expired": finished, but not back
        return FAIL, f"回答是「登入過期」（{ob['login_errors']} 次），沒有真的接回"
    s = ob.get("back_s")
    if s is None:
        return FAIL, f"{limit} 秒內沒有再送出請求"
    if s > limit:
        return FAIL, f"{round(s)} 秒才接回（超過 {limit} 秒）"
    return PASS, ""


def hung(ob):
    """S9, the pane whose CLI froze mid-turn. ob: stuck_s (first seen flagged as stuck), reopen_s (first seen with a new
    CLI), reopens, back_s (first request after it), all in seconds from the freeze; old_alive, same_session, history_ok,
    account_ok, stuck_at_end."""
    if ob.get("stuck_s") is None:
        return FAIL, "卡死後一直沒有被標成卡住"
    if ob.get("reopen_s") is None:
        return FAIL, "卡死後沒有自動重開"
    if min(ob["stuck_s"], ob["reopen_s"]) < QUIET_S:
        return FAIL, f"安靜不到 {QUIET_S // 60} 分鐘就動作（標記 {round(ob['stuck_s'])} 秒、重開 {round(ob['reopen_s'])} 秒）"
    if ob.get("reopens", 1) != 1:
        return FAIL, f"重開了 {ob['reopens']} 次"
    if ob.get("old_alive"):
        return FAIL, "重開後舊的 CLI 程序還在"
    if not ob.get("same_session"):
        return FAIL, "重開後不是原本的對話"
    if ob.get("account_ok") is not True:
        return FAIL, f"重開後帳號變了：{ob.get('account')}（應為 {ob.get('want_account')}）"
    if ob.get("back_s") is None or ob["back_s"] > HUNG_LIMIT_S:
        return FAIL, f"重開後沒有在 {HUNG_LIMIT_S} 秒內回應"
    if not ob.get("history_ok"):
        return FAIL, "重開後的請求沒有帶原本的對話內容"
    if ob.get("stuck_at_end"):
        return FAIL, "重開並回應後仍標成卡住"
    return PASS, ""


def kept(ob):
    """S9, a pane that must be left alone. ob: reopened, stuck_s, watched_s (how long its stuck mark was readable),
    account_ok, mark_ok (being marked is expected of it), problem (what else went wrong with it, or None)."""
    if ob.get("reopened"):
        return FAIL, "不該重開卻被重開了"
    if ob.get("stuck_s") is not None and not ob.get("mark_ok"):
        return FAIL, f"不該標成卡住卻標了（{round(ob['stuck_s'])} 秒）"
    if ob.get("account_ok") is not True:
        return FAIL, f"帳號變了：{ob.get('account')}（應為 {ob.get('want_account')}）"
    if (ob.get("watched_s") or 0) < KEEP_WATCH_S:
        return FAIL, f"只觀察到 {round(ob.get('watched_s') or 0)} 秒，不足 {KEEP_WATCH_S} 秒"
    if ob.get("problem"):
        return FAIL, ob["problem"]
    return PASS, ""


def held_up(guard_s, stuck_s, done_s, turn_done, stuck_at_end):
    """S9, the pane with a command running below a silent CLI: what went wrong besides a reopen, or None. guard_s: when
    everything but the running command allowed a reopen. The watch acts within 270 s of the mark (one 180 s old
    reading, a 30 s round, 60 s of standing), so the command must outlast that or nothing was held back."""
    if stuck_s is None or guard_s is None:
        return "沒有確認到只剩「底下有程序」這道保護在擋，等於沒驗到"
    if done_s is None:
        return "底下的指令沒有跑完"
    if done_s - stuck_s < 300:
        return f"標成卡住後指令只再跑了 {round(done_s - stuck_s)} 秒，不足 300 秒，等於沒驗到"
    if not turn_done:
        return "指令跑完後回合沒有結束"
    if stuck_at_end:
        return "指令跑完後仍標成卡住"
    return None


def complete(rows, expected):
    """rows plus a MISSING row for every expected scenario that left none."""
    have = {r.get("scenario") for r in rows}
    return rows + [{"scenario": k, "title": "", "status": MISSING, "reason": "沒有這一項的結果", "panes": []}
                   for k in expected if k not in have]


def exit_code(rows):
    """0 only when there are results and every one passed: skipped and missing count as not passed."""
    return 0 if rows and all(r.get("status") == PASS for r in rows) else 1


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
    ruled = any(p.get("rule") for p in panes)
    if bad:
        return FAIL, f"{len(bad)}/{len(panes)} 格{'不符預期' if ruled else '沒接回'}：" + "、".join(p["pane"] for p in bad), slow
    return PASS, f"{len(panes)}/{len(panes)} 格{'符合預期' if ruled else '接回'}", slow


def helped(panes, untouched):
    """The panes nobody wrote to that had not moved when the drill first wrote to another one. That message can meet the
    limit too and make the app move them all, so what they did later is not the app acting by itself."""
    return [p["pane"] for p in panes if p["pane"] in untouched and p.get("first_probe_s") is not None
            and (p.get("back_s") is None or p["back_s"] >= p["first_probe_s"])]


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
