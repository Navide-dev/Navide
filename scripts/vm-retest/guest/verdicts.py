# verdicts.py: PASS / FAIL / SKIP rules for the account, What's New, add-menu and commander checks, as pure
# functions of what a driver observed. Each returns (status, reason). The guest drivers call them live;
# host/replay-verdicts.py calls them on the rows an earlier round left in results.jsonl.
#   SKIP = the check could not exercise the feature (a precondition the product does not control was missing,
#          or the step was a no-op by design). It never hides a product failure: the reason says what blocked it.
import hashlib, re

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
TOUR_RE = re.compile(r"STEP \d+ OF \d+", re.I)


def cred_fp(value):
    """Fingerprint of a (fake) credential: what stub.py logs and acct.py compares, never the value itself."""
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def tour_step(text):
    m = TOUR_RE.search(text or "")
    return m.group(0) if m else None


def whats_new(modal, install, version):
    """modal: the modal's text or ''. install: 'fresh' | 'update' | None (not told)."""
    if install == "fresh":
        if modal:
            return FAIL, "What's New showed on a fresh install (the wizard should only baseline the version)"
        return SKIP, "fresh install: the first-run wizard baselines the version, What's New is not shown by design"
    if not modal:
        return FAIL, "no What's New modal" + ("" if install else " (INSTALL not set: say INSTALL=fresh or INSTALL=update)")
    if f"v{version}" not in modal:
        return FAIL, f"modal is not the v{version} entry: {modal[:80]}"
    return PASS, ""


def accounts_page(cards, tour):
    if cards:
        return PASS, f"{cards} cards"
    if tour:
        return SKIP, f"welcome tour ({tour}) overlays the window, so Settings cannot open; finish or skip the tour first"
    return FAIL, "Settings -> Accounts showed no account cards"


def pane_switch(resp, before, target, after, name_kept, restarted, resume, win):
    """cli_account_switch of one pane. before/after: the pane's profile id before and after; target: requested id.
    Conversation continuity is judged by acct.py convcheck (the stub CLI does not redraw old turns after --resume,
    so the pane's log never shows them)."""
    resp = resp or {}
    if before is not None and before == target:
        if resp.get("ok"):
            return SKIP, f"the pane was already on {target}: the switch is a no-op"
        return FAIL, f"no-op switch to the current account was refused: {resp.get('status')} {resp.get('error') or ''}".strip()
    if not resp.get("ok"):
        return FAIL, f"switch refused: {resp.get('status')} {resp.get('error') or ''}".strip()
    if after != target:
        return FAIL, f"pane runs on {after}, wanted {target}"
    if not name_kept:
        return FAIL, "pane name lost after the restart"
    if not win and not (restarted and resume):
        return FAIL, f"no restart with --resume (restarted={restarted} resume={resume})"
    return PASS, ""


def from_field(rows, befores):
    """rows: account_switch_log entries. befores: {request id (str): the pane's profile id before that switch}.
    A completed switch must record the account it left. A no-op (the pane was already on the target) records
    from == to, which is correct; from == to on a real switch is the 0.2.51 bug and stays a FAIL."""
    done = [r for r in rows if str(r.get("status")).startswith("switched")]
    real, bad = [], []
    for r in done:
        b = befores.get(str(r.get("id")))
        if r.get("from_profile_id") and r.get("from_profile_id") == r.get("to_profile_id") and b == r.get("to_profile_id"):
            continue
        real.append(r)
        if not r.get("from_profile_id") or r.get("from_profile_id") == r.get("to_profile_id") or (b is not None and r.get("from_profile_id") != b):
            bad.append(r)
    if not done:
        return FAIL, "no completed switch in account_switch_log"
    if not real:
        return SKIP, "every completed switch was a no-op (pane already on the target)"
    if bad:
        return FAIL, "wrong from on " + ", ".join(f"#{r.get('id')} {r.get('from_profile_id')}->{r.get('to_profile_id')}" for r in bad)
    return PASS, f"{len(real)} switch(es) record the account they left"


def commander_created(reused, pane, detail, name):
    if reused:
        return SKIP, "NAME given: an existing commander was reused, creation through the bot card was not exercised"
    if not pane:
        return FAIL, "no pane with the commander's name appeared"
    if not detail or name not in detail:
        return FAIL, f"detail 'current pane' does not show it: {detail}"
    return PASS, ""


def commander_follow(new_pane, detail, name, old_live):
    """After a rebuild. The detail page resolves the name through the commander's stored pane id, so showing the
    name once the old pane is gone means it is bound to the new pane. (commander_list does not return the pane id,
    so it cannot be the evidence.) old_live None = not checked."""
    if not new_pane:
        return FAIL, "the pane was not rebuilt (no new pane with that name)"
    if not detail or name not in detail or "沒有" in detail or "None" in detail:
        return FAIL, f"detail 'current pane' is not the commander's pane: {detail}"
    if old_live:
        return FAIL, "the old pane is still live, so the detail page may be reading it"
    return PASS, ""


def migration_wait(lines, marker):
    """True when the startup migration has visibly finished (its log lines or its marker), so judging can start."""
    return bool(marker) or any("login migration: " in l for l in lines)


def failover(moved, failover_state, runs_on=None):
    """runs_on: the pane's cli_get_status account.runs_on before the limit hit. quota_failover cancels with
    credential-override when no affected pane takes its credential from the vault; a pane fixed to its account
    (account-dir) is one of those by design. A following pane cancelled that way is a failure."""
    if moved:
        return PASS, ""
    if "credential-override" in (failover_state or ""):
        if runs_on == "account-dir":
            return SKIP, "m1 is fixed to its account (runs_on=account-dir), so failover leaves it and cancels with credential-override by design"
        return FAIL, f"failover cancelled with credential-override although m1 follows the active account (runs_on={runs_on})"
    return FAIL, "the pane stayed on the full account"


def failover_token(after_auth, want_fp, from_fp):
    """The last step of an automatic switch: after it, the pane's requests carry the new account's login.
    after_auth: the stub's "auth" field on the first request after the switch."""
    if not after_auth:
        return SKIP, "no request after the switch reached the stub (or the stub predates its auth field)"
    if after_auth.startswith("api-key:"):
        return SKIP, "the stub runs in API-key mode, so the CLI ignores the account's login; run acct.py oauthstub with STUB_AUTH=oauth first"
    if after_auth == "bearer:" + (want_fp or ""):
        return PASS, "requests carry the new account's login"
    if from_fp and after_auth == "bearer:" + from_fp:
        return FAIL, "requests still carry the old account's login"
    return FAIL, f"requests carry an unknown login ({after_auth})"


LOG_TS = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+\]")
FRAME = re.compile(r'File "(.+?)", line (\d+), in (\S+)')


def _frame(line):
    m = FRAME.search(line)
    name = re.split(r"[\\/]", m.group(1))[-1]
    return f"{name}:{m.group(2)} {m.group(3)}"


def watchdog_stalls(text, since=None, want=None):
    """Event-loop stalls (loop_watchdog, >= 2 s) in a backend.log, counted only from the build under test.
    backend.log keeps growing across installs, so the old build's stalls sit in the same file. The cut is the
    first "starting backend version=<want>" line, else the first line at or after `since` ("YYYY-MM-DD HH:MM:SS",
    or "HH:MM:SS" on the log's own date), else the whole log. Returns (stalls, scope); stalls is None when
    nothing was logged after `since`."""
    lines = text.splitlines(); start, scope = 0, "whole log (set WANT or WATCHDOG_SINCE to skip the old build)"
    if want:
        i = next((k for k, l in enumerate(lines) if f"starting backend version={want}" in l), None)
        if i is not None: start, scope = i, f"from the first start of {want}"
    if not start and since:
        for k, l in enumerate(lines):
            m = LOG_TS.match(l)
            if m and (m.group(1) if len(since) > 8 else m.group(1)[11:]) >= since:
                start, scope = k, f"from {since}"; break
        else:
            return None, f"nothing logged at or after {since}"
    stalls, cur = [], None
    for l in lines[start:]:
        m = LOG_TS.match(l)
        if m and "event loop stalled for" in l:
            cur = {"at": m.group(1)[11:], "secs": float(re.search(r"stalled for ([0-9.]+)s", l).group(1)), "stack": []}
            stalls.append(cur); continue
        if m:
            cur = None
            r = re.search(r"recovered after ([0-9.]+)s", l)
            if r and stalls: stalls[-1]["secs"] = max(stalls[-1]["secs"], float(r.group(1)))
        elif cur is not None and l.strip():
            cur["stack"].append(l.strip())
    for st in stalls:
        pairs = [(l, _frame(l)) for l in st["stack"] if FRAME.search(l)]
        frames = [f for _, f in pairs]
        ours = [f for l, f in pairs if "agent_team_backend" in l]
        if not frames:
            st["where"] = "loop thread not identified" if any("not identified" in x for x in st["stack"]) else "no stack"
        else:
            st["where"] = (ours[-1] + " > " if ours and ours[-1] != frames[-1] else "") + frames[-1]
    return stalls, scope


def watchdog(text, since=None, want=None):
    if text is None:
        return SKIP, "backend.log not found"
    stalls, scope = watchdog_stalls(text, since, want)
    if stalls is None:
        return SKIP, scope
    if not stalls:
        return PASS, f"no event-loop stall [{scope}]"
    return FAIL, "; ".join(f"{s['at']} {s['secs']:.1f}s at {s['where']}" for s in stalls) + f" [{scope}]"


def delete_owner(resp_text, gone, owner, live_email, want_email):
    if not gone and any(k in (resp_text or "") for k in ("PROFILE_ACTIVE", "HOME_LOGIN_IN_USE", "ACCOUNT_DIR_IN_USE")):
        return SKIP, "the account was still in use, so the delete was refused by design (that is e1); delete2 closes the panes first"
    if gone and owner == "__default__" and live_email == want_email:
        return PASS, ""
    return FAIL, f"gone={gone} owner={owner} live={live_email}"


def interrupt(busy, badge_or_hit, toast):
    """(badge verdict, toast verdict) for d1. Without a running turn there is nothing to interrupt."""
    if not busy:
        r = (SKIP, "the pane was not busy when the switch happened, so there was no turn to interrupt")
        return r, r
    return ((PASS, "") if badge_or_hit else (FAIL, "no 'Switch interrupted' badge")), ((PASS, "") if toast else (FAIL, "no toast"))
