"""Account auto-repair (D7) never touches the quota path.

usage_service.py and quota_failover.py, minus the login-harvest functions
D7 changes or adds, must read line for line as main had them when D7 was
reviewed (blank lines aside: a removed function leaves some behind). The
switch has no say over this code, so it holds whether D7 is on or off.

A deliberate change to the quota path updates the digest here and says so
in review.
"""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "agent_team_backend"

#: The functions D7 changes (sign-in harvest) or adds; nothing else may differ.
D7_LOGIN_FUNCTIONS = frozenset({
    "_dedupe_harvested_login", "_harvest_login_home_locked", "_slot_secret",
    "_live_fingerprint", "_pre_login_secret", "_compare_live_to_slot",
    "_profile_name", "_follow_live_account",
})

#: sha256 of each module's remaining non-blank lines on main (6d2b4fa6).
#: quota_failover was updated deliberately in 0.2.32 for the removal of the
#: portable-credential feature: credential_env_vars reads only
#: AccountSwitchSpec.credential_env_vars (same names, same order), and
#: pane_auth_scope loses its portable_slot_id parameter and "portable" source.
#: Both modules were updated deliberately in 0.2.36 for API key accounts: the
#: usage poll skips an active codex key, and _login_state holds a key back from
#: failover until the user opts in.
#: Both modules were updated deliberately in 0.2.37 for accounts with no 5-hour
#: window: _quota_verdict accepts a window a successful read proved absent, and
#: _cache_safe_snapshot keeps that field. An account that reports its windows is
#: judged as before (test_quota_verdict_unchanged.py).
#: quota_failover was updated deliberately in 0.2.42 for the auto-continue
#: notice (plan agent-0-2-42_3f728e P3): add_commit_listener and
#: _notify_commit_listeners, called once at the end of _after_commit, hand a
#: copy of the committed switch to failover_notice on its own task. Nothing
#: in detection, ranking, the budget, the swap or the audit row changed.
#: quota_failover was updated deliberately in 0.2.44 for the user's account
#: order (user-approved rule A, 2026-11-16): rank_candidates takes slot_order
#: and sorts eligible accounts by their position in it first; candidates()
#: passes the profiles store's slotOrder. With no order the sort key reduces
#: to the old tier/headroom/fetchedAt/slotId one (test_quota_failover
#: regression tests). Exclusion, detection, the budget and the swap are as
#: before.
#: usage_service was updated deliberately in 0.2.45 for the badge stuck on
#: "reading" (user-authorized 2026-11-20): poll_once resolves the active Claude
#: account again when a switch lands before its reads start (instead of
#: running them and discarding them), publishes the active account's reading
#: as soon as it lands when parked reads are still out, and the reading mark
#: carries refreshPendingSince. Switch decisions, credentials and failover
#: are untouched.
#: quota_failover was updated deliberately in 0.2.47 for smooth account
#: switching (plan 0-2-47_c72cd8 t6): an automatic switch no longer gives up
#: when only some panes take their credential from the environment (it moves
#: the vault-backed panes and names the rest, as a manual switch already did;
#: it still refuses when every pane is overridden), the commit event carries
#: overriddenPanes, and an open incident left in notify-stopped is reminded
#: (15 min, then every 2 h) and expires after 6 h or at its window's reset
#: (_watch_stuck / _stuck_due / add_stuck_listener). Detection, ranking, the
#: budget, the swap and the audit row are unchanged.
#: usage_service was updated deliberately in 0.2.51 for dead claude logins
#: (user-authorized 2026-11-30, bug c): poll_once gives an account whose own
#: config dir login ended an "expired" reading without booting a CLI
#: (_claude_dead_account_dirs, _dead_dir_snapshot), and every kept claude
#: reading goes through _tell_claude_login, which marks a dead account dir
#: and raises (or, on an ok read, clears) the identity notice. Readings,
#: cooldowns, failover input and the cache are as before.
#: usage_service was updated deliberately in 0.2.51 for one login per claude
#: account (plan plan_fb667e scheme A, user-approved 2026-11-30): a claude
#: sign-in lands in the account's own login, so start_login_watch hands it to
#: the account-dir watch, and _account_dir_login_watch asks the vault for the
#: account's one login (claude_signed_in / claude_login_identity — ~/.claude
#: for its owner). Only the sign-in watches changed; polling, readings and
#: failover input are as before.
#: quota_failover was updated deliberately in 0.2.51 for one login per claude
#: account (plan fb667e, scheme A, user-approved 2026-11-30): claude joins
#: CONFIG_DIR_SWITCH_AGENTS, whose switch moves no credential — _login_state
#: reads the target account's own dir (claude_switch_dirs.signed_in), and
#: _commit skips live_drift, the login-home harvest and vault.switch for those
#: agents, then persists the default and bumps the epoch as before. Detection,
#: ranking, the budget, the restart/resume transaction and the audit row are
#: unchanged; every other vendor's swap is untouched.
#: usage_service was updated deliberately again in 0.2.51 (VM retest of plan
#: fb667e): each claude account's quota is read where its one login lives —
#: the real ~/.claude for its owner (claude_home_owner), which need not be the
#: active account, and its own config dir for every other account, the
#: built-in Default included once another account owns ~/.claude. Before,
#: the ~/.claude reading was filed under the active account and Default was
#: never read, so failover had no figure for its candidates.
#: quota_failover was updated deliberately in 0.2.53 (12-04 weekly exhaustion
#: that never failed over; Navide指揮-approved fix/quota-failover-not-firing-0253):
#: a report is filed under the account the pane's running process records, not
#: a stale history pin; a run refused before it proposed any switch no longer
#: swallows the active account's exhaustion; the usage poll opens an incident
#: for the spent active account (once per window, never from a reading older
#: than the last switch, never under the "off" policy) and supersedes such a
#: stopped run by the same rule as a pane's report; "no-candidate" is
#: announced at once; incidents log their opening and stop. The budget, the
#: ranking and the switch transaction are unchanged.
#: quota_failover was updated deliberately in 0.2.54 (plan_054cc6 A8, approved
#: by the user 12-04 20:07): the "3 automatic switches per 5 hours" ceiling is
#: gone (AUTO_BUDGET_MAX / AUTO_BUDGET_WINDOW_S removed, the budget no longer
#: reports limit/windowSec). The 10-minute spacing and the chained-exhaustion
#: stop that keeps two accounts from bouncing are unchanged.
#: Same branch, after review: budget() no longer reads the whole audit
#: history; the latest counted swap and the count inside the 10-minute gap
#: come off a partial index (schema step 2, quota_failover_switches_counted),
#: and `used` is the count inside the gap.
#: quota_failover was updated deliberately in 0.2.55 (12-06 pane stuck on the
#: limit menu for two hours; user-authorized 12-06 22:22, plan 0-2-55_2e36ec
#: F1): a pane the commit finds working no longer cancels the switch
#: ("pane-became-busy"). The transaction goes back to waiting-safe
#: (_park_busy) and the backend asks that pane's window again once it is no
#: longer working (recommit:<id>, _recommit), under the same WAIT_SAFE_MAX_S
#: ceiling, re-armed on every park from when the waiting began. A parked pane
#: closed while it waits drops out instead of cancelling the switch.
#: Detection, ranking, the budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.55 (user's MCP spec 12-08
#: 17:28, item 3; Navide指揮 dispatch feat/pane-rebuild-mcp-0255): two
#: read/record helpers serve the post-switch readiness check
#: (pane_readiness.py, a commit listener): readiness_targets names
#: the moved panes by their current id, record_readiness keeps its rows on the
#: incident (Incident.readiness, to_dict "readiness"). Detection, ranking, the
#: budget, the swap and settling are unchanged.
#: quota_failover was updated deliberately in 0.2.55 (12-08 automatic switching
#: stopped after a resumed pane repainted the old account's limit; Navide指揮
#: dispatch fix/account-mismatch-failover-0255, item 5): a cli-text report
#: whose text was seen before the last committed swap is untrusted
#: ("cli-text-stale-epoch"), and one that would chain onto an earlier run while
#: the account's own reading, taken after that swap, shows quota left is
#: untrusted too ("cli-text-usage-has-headroom", _cli_text_contradicted).
#: Ranking, the budget, the swap and settling are unchanged.
#: quota_failover was updated deliberately in 0.2.55 (12-08 "automatic switching
#: is still blocked"; Navide指揮 dispatch fix/failover-rearm-0255, items a-c):
#: (a) a run stopped for "no-candidate", "chained-exhaustion" or the swap
#: spacing is re-armed when another account reads fresh headroom after the
#: stop (_rearm_recovered, once per account per run, "auto" policy only);
#: (b) when such a run expires while the pool is still on the spent account,
#: the poll may open a fresh run from the same window; (c) a switch made
#: outside this module counts as the last account change for cli-text
#: staleness, and limit text that would chain inside CLI_TEXT_REPAINT_GRACE_S
#: of a switch is believed only when the account's reading says spent.
#: Ranking, the budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.56 (12-11 an automatic switch
#: cancelled for good because a pane opened while it waited; user chose "queue
#: it", scheme A, Navide指揮 dispatch fix/account-switch-queue-0256): a pane the
#: commit finds that was not in the prepare joins the transaction and is parked
#: like a busy one (_park_busy, asked again by _recommit) instead of cancelling
#: it ("new-pane-during-prepare"). Detection, ranking, the budget and the swap
#: are unchanged.
#: quota_failover was updated deliberately in 0.2.57 (12-12, plan tg_6e9f17;
#: Navide指揮-approved fix/account-switch-continue-2-0257): on_manual_switch
#: closes an open incident early with reason "manual-switch" when the user
#: switches to an account other than the exhausted one (the incident's
#: outgoing slot) — the end stuck-expired would reach hours later. A manual
#: switch back onto the exhausted account keeps the old behaviour (open,
#: notify-stopped). Detection, ranking, the budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.57 by three reviewed and
#: merged commits (Navide指揮 confirmed, 12-15 fullsuite fix): 3655f982c adds
#: add_confirmation_listener / _tell_confirmations, a notice when a manual
#: switch starts or stops waiting for its new conversation (the chat asks the
#: same question); 2bc690174 adds cancel_confirmation, which refuses a late no
#: once the switch was confirmed; f36a981d8 adds holds_limit_notice, a
#: read-only check whether a chat holds its usage-limit notice while a switch
#: carries on. No auto-repair change; detection, ranking, the budget, the swap
#: and the audit row are unchanged.
#: Both modules were updated deliberately for Antigravity quotas read through
#: `agy usage --json`, which are per model group ("-model" kinds).
#: quota_failover: _ledger_vetoes skips open cycles of a "-model" window, as
#: _binding_windows already does for readings, so one spent model group no
#: longer excludes the account from the candidates. This also applies to
#: claude's weekly-model. usage_service: only the docstring and comments about
#: the antigravity fetcher changed. Detection, the ranking order, the budget
#: and the swap are unchanged.
#: usage_service: a reading flagged ``costlyRead`` by a vendor other than
#: claude (``agy usage`` starts the CLI) now waits CLI_USAGE_READ_INTERVAL
#: before the next read, as claude's panel read already does. The poll order,
#: what is read and the failover notices are unchanged.
#: quota_failover was updated deliberately in 0.2.58 (12-15 incident
#: 593effc65c1c, Navide指揮 dispatch fix/failover-no-candidate-0258):
#: _ledger_vetoes takes the candidates' snapshots, and a usage reading taken
#: after a slot's exhaustion stamp lifts that slot's ledger veto (the reading
#: then decides, so a reading at 100 % still excludes it). A stamp newer than
#: the last reading still vetoes. Detection, the ranking order, the budget and
#: the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.58 (12-14 03:29:50Z stamp on
#: Account 5, Navide指揮 dispatch fix/failover-stamp-wrong-slot-0258): adds
#: cli_text_repaint, a read-only wrapper of _cli_text_contradicted that
#: tokens.quota_exhausted asks before stamping the quota ledger, so a limit
#: message repainted by a resume onto a new account does not stamp it.
#: Detection, the ranking, the budget and the swap are unchanged.
#: Both modules were updated deliberately in 0.2.58 for one config home per
#: codex / kimi account (CLI credential standard, line B, user-approved
#: 12-16): quota_failover.config_dir_switch adds codex / kimi to the agents
#: whose switch moves no credential once account_home_migration has run, and
#: _login_state reads the target account's own home (account_homes.signed_in).
#: usage_service reads the active codex / kimi account's quota from that
#: account's own home, in memory only (_active_account_home,
#: _fetch_account_home), and a sign-in into an account home is watched by its
#: login file (start_account_home_login_watch). A committed codex / kimi
#: switch also repoints the real home's login link to the incoming account
#: (account_homes.point_real_home), so the CLI run outside Navide follows it
#: as it did when the switch rewrote the live file. Detection, ranking, the
#: budget, the restart/resume transaction and every other vendor are unchanged.
#: usage_service was updated deliberately in 0.2.58 (user, 12-16 16:06, Navide指揮
#: dispatch fix/agy-usage-interval-30m-0258): CLI_USAGE_READ_INTERVAL, the wait
#: after an ``agy usage`` read, goes from 15 to 30 minutes. Claude's panel read
#: interval, the poll order, what is read and the failover notices are unchanged.
#: usage_service was updated deliberately in 0.2.58 (user, 12-16 21:02, Navide指揮
#: R7 a, feat/quota-reset-persist-0258): a successful read of another vendor's
#: active account is saved to usage-cache.json through _cache_safe_snapshot
#: (figures, reset times, plan name; never errors or tokens), and _load_cache
#: restores every vendor's accounts instead of only Claude's. What is read,
#: when, switch decisions, credentials and failover are unchanged.
#: quota_failover was updated deliberately in 0.2.58 (user, 12-16 a, Navide指揮
#: dispatch fix/failover-same-account-0258): candidates() reads each slot's
#: account identity and marks a slot holding the account already in use
#: excluded "same-account", so an automatic switch never targets the same
#: login under another slot. A manual switch, detection, the budget and the
#: restart/resume transaction are unchanged.
#: quota_failover was updated deliberately in 0.2.58 (12-17, Navide指揮 dispatch
#: feat/failover-earliest-reset-0258): after the user's own account order,
#: accounts with quota rank by the soonest quota reset, then by headroom, and
#: candidate rows carry resetsAt; with every account spent the stopped run
#: arms a timer for the first reset and takes that account up then (auto
#: policy only). Spent accounts stay excluded.
#: quota_failover was updated deliberately in 0.2.58 (12-17, Navide指揮 dispatch
#: fix/failover-reset-timer-persist-0258): that wait (account, the account it
#: left, reset time) is kept in navide.db and armed again at startup, so a
#: restart no longer drops it; it is dropped once taken or when the pool moved.
#: Detection, the budget, manual switches and the restart/resume transaction
#: are unchanged by both.
#: quota_failover was updated deliberately in 0.2.59 (12-14 .. 12-17 no-candidate
#: stops, Navide指揮 dispatch fix/failover-exclusion-reason-0259): a no-candidate
#: stop logs why each account was passed over (c2db9d925), and a cli-text
#: report is a repaint (untrusted, nothing stamped) when it arrives within
#: CLI_TEXT_REPAINT_GRACE_S of the pool switching onto the account it is
#: attributed to (any switch, not only one it would chain onto) or of the
#: pane's own process starting, unless the account's own reading is spent
#: (_cli_text_repaint_reason). Ranking, the budget and the swap are unchanged.
#: cli_text_repaint, asked by tokens.quota_exhausted before a ledger stamp,
#: also declines a pane whose running process is on another account and the
#: same repaint window. A newer successful reading still lifts a wrong stamp.
#: _try_automatic: a run for an account that is no longer the active one
#: reopens the panes still running on it (those a switch moves) on the active
#: account when that one is usable (_slot_usable, _move_to_current: no
#: credential moves, one automatic-swap row, the same spacing), and otherwise
#: switches the pool from the active account to the first eligible one in the
#: user's order instead of stopping on stale_state / no-candidate.
#: _move_to_current moves only panes whose spawn asked for no account or for
#: the active one (_spawn_request, ws_handlers records requested_profile_id);
#: with none left nothing is recorded or spent and the run goes on as before.
#: usage_service was updated deliberately in 0.2.59 (Navide指揮 dispatch
#: fix/default-login-isolated-0259): the pending login-home harvest also covers
#: each CLI's built-in Default slot and returns (agent, slot) pairs, and the
#: "login-harvest" broadcast names the CLIs whose Default was harvested
#: (_harvested). Quota reads, snapshots and the failover hand-off are unchanged.
#: quota_failover was updated deliberately in 0.2.59 (Navide指揮 dispatch
#: fix/release-restore-and-reset-precision-0259): report() called
#: quota_ledger.mark_exhausted without reset_precision, which the ledger reads
#: as "unknown" and declines, so a report never stamped. It now stamps only a
#: report whose reset_precision is "exact", with its window kind, and only when
#: cli_text_repaint (the check tokens.quota_exhausted asks: the pane's running
#: account, the repaint grace after a switch or the pane's start, a reading
#: with headroom) lets it; the usage poll's own report says "exact" (the reset
#: time is the reading's). Detection, trust, ranking, the budget and the swap
#: are unchanged.
#: quota_failover was updated deliberately in 0.2.59 (Navide指揮 decision on
#: the 12-20 five-hour stall, fix/failover-stall-0259): when ack() cancels a
#: run because one pane is not ready (a pane on a permission prompt, say), it
#: logs the incident, the reason, the pane and its workspace, and keeps that
#: pane on the incident (blocked_pane, "blockedPane" in to_dict and in the
#: quota_failover.stuck event while that answer is still the stop reason) so
#: a reminder can name it. When and why a run stops, ranking, the budget and
#: the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.59 (12-20 five-hour stall;
#: design B decided by the CEO (Navide指揮) under the user's authority
#: (12-20 12:24); fix/failover-stall-0259 →
#: feat/failover-per-pane-0259): in an automatic restart switch of an agent
#: whose accounts each run in their own config dir (config_dir_switch), a pane
#: answering permission-pending no longer cancels the run. ack() moves it to
#: the transaction's deferred_panes, the commit leaves it on its account, and
#: the others switch as before. Once it answers ready it alone follows the
#: account the pool is on then (_follow_deferred: a follow-up transaction of
#: the same incident, automatic=False so the budget does not count it, proven
#: and settled through the existing restart path), or stays and is reported
#: when that account cannot take it. The stop log line and the reminder naming
#: the pane fire only where the run still stops: other vendors and manual
#: switches (unchanged), or a held pane still waiting after DEFERRED_WAIT_S,
#: reminded about on the STUCK_* clock until it expires. Busy and
#: input-pending handling, ranking, the budget and the swap are unchanged.
#: quota_failover was updated again in 0.2.59 for the same decision (12-20
#: five-hour stall; design B decided by the CEO (Navide指揮) under the user's
#: authority): the final quota_failover.stuck notice of a held pane that did
#: not follow carries heldPane {paneId, workspacePath, end}, end being
#: "unanswered", "no-account" or "failed" (_held_end), so the window and the
#: chats can say how it ended in the user's words instead of a reason code.
#: When a pane is held, follows or stays is unchanged.
#: quota_failover was updated deliberately in 0.2.59 (開發指揮 dispatch
#: fix/failover-pinned-exhaustion-0259, 12-21 restart: six chained-exhaustion
#: runs from panes fixed to three spent accounts while Default had quota):
#: report() refuses (PANE_FIXED, no incident) a usage-window report from a pane
#: whose live terminal is fixed in its own account dir on an account other
#: than the active one, only when it is a claude pane under the automatic
#: policy and the window says it will move that pane back itself
#: (pin_release); every other report opens the run as before; when a run for
#: an account the pool already left finds the active account usable but no
#: following pane to move, it closes ("current-usable") instead of proposing a
#: switch with the stale expected_current; Incident keeps the accounts that ran
#: out in ``exhausted`` apart from the candidates switched to in ``tried``, so
#: an account back from its reset is a candidate again. The budget, the swap
#: and the audit row are unchanged.
#: usage_service was updated deliberately in 0.2.59 (plan mcp_98adcf, C2,
#: feat/login-expiry-notice-0259): a read of any CLI other than claude now also
#: tells identity_notice (_tell_cli_login) — "expired" raises a sign-in notice
#: naming the CLI and the account, "ok" clears it. Quota reads, snapshots, the
#: cooldowns and the failover hand-off are unchanged.
MAIN_DIGESTS = {
    "usage_service": (
        "084a193cce58a3327716b0686d5557ba0d7b57d2accfd663246e9d93a65c79f6", D7_LOGIN_FUNCTIONS,
    ),
    "quota_failover": (
        "2669d1234908a07a425ff84ade9247ccb56a967dbce6bab6b059b66fcea2f0ce", frozenset(),
    ),
}


def quota_path_digest(source: str, skip: frozenset[str]) -> str:
    tree = ast.parse(source)
    lines = source.splitlines()
    cut = [
        ((node.decorator_list[0].lineno if node.decorator_list else node.lineno) - 1, node.end_lineno)
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in skip
    ]
    kept = [
        line for i, line in enumerate(lines)
        if line.strip() and not any(start <= i < end for start, end in cut)
    ]
    return hashlib.sha256("\n".join(kept).encode("utf-8")).hexdigest()


@pytest.mark.parametrize("module", sorted(MAIN_DIGESTS))
def test_the_quota_path_reads_as_main_had_it(module: str) -> None:
    digest, skip = MAIN_DIGESTS[module]
    source = (PACKAGE / f"{module}.py").read_text(encoding="utf-8")

    assert quota_path_digest(source, skip) == digest
