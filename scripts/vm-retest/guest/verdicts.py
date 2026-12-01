# verdicts.py: PASS / FAIL / SKIP rules for the account, What's New, add-menu and commander checks, as pure
# functions of what a driver observed. Each returns (status, reason). The guest drivers call them live;
# host/replay-verdicts.py calls them on the rows an earlier round left in results.jsonl.
#   SKIP = the check could not exercise the feature (a precondition the product does not control was missing,
#          or the step was a no-op by design). It never hides a product failure: the reason says what blocked it.
import re

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
TOUR_RE = re.compile(r"STEP \d+ OF \d+", re.I)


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


def failover(moved, failover_state):
    if moved:
        return PASS, ""
    if "credential-override" in (failover_state or ""):
        return SKIP, "failover stopped at credential-override: the stub CLI runs with ANTHROPIC_* set, which pins the credential by design"
    return FAIL, "the pane stayed on the full account"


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
