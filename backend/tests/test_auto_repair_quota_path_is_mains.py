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
#: usage_service was updated deliberately in 0.2.60 (design of 12-25, quota
#: failover change of the same day below): once a sign-in pane is gone its login
#: is taken over at once (collect_sign_in), readings under way of that account
#: are dropped and a new one is asked for (drop_reads), and a dropped claude
#: reading no longer puts the next one off, unless the server said to wait.
#: usage_service was updated deliberately in 0.2.60 (decided 12-25, quota
#: failover change of the same day below): it knows which accounts were not read
#: since Navide started or since a sign-in (unread). What is read, shown and
#: saved is unchanged.
#: usage_service was updated deliberately in 0.2.60 (Navide指揮 decision of
#: 12-25, fix/relogin-watch-0260): the watch of a claude sign-in
#: (_account_dir_login_watch) on an account that could already sign in is over
#: only when the login ends at another time or names another account. Quota
#: reads, snapshots, the harvest and the failover hand-off are unchanged.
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
#: quota_failover was updated deliberately in 0.2.60 (開發指揮-2 dispatch
#: fix/auto-switch-follow-0260): the window restarts the panes of a switch one
#: after another, and settle() now gives a switch still settling the full
#: SETTLE_TIMEOUT_S again each time a pane is back. Before, the wait ran from
#: the commit alone, so a long run closed under the panes still to come and
#: their restarts were refused. When no pane reports for that long it closes as
#: before ("quota-unconfirmed"). When a switch starts, which account it picks,
#: the budget, the spacing and the swap are unchanged. Same dispatch, second
#: change: where a pane may stay behind (_may_defer,
#: unchanged), typed text, background work or no way back holds back only the
#: pane that has it, as a prompt already did (HOLD_REASONS); before, it cancelled
#: the switch for every pane. Third change: when the
#: account a run switched onto runs out too, the run goes on to the next account
#: with quota instead of stopping ("chained-exhaustion" is kept for the policies
#: that never switch by themselves); held back by the 10-minute spacing, which is
#: unchanged, it tries again when that has passed; an account tried earlier in
#: the run is a candidate again once its reading shows quota, so an API key is
#: still used only when every subscription is spent. Fourth change: a report from
#: a pane still on an account the pool has left joins the open run for the
#: current one instead of ending it; a held pane is not moved onto an account the
#: pool is leaving, and a later switch takes over an earlier one's wait for it.
#: Fifth change (review of 02b990382): settle() takes "held", for a pane that was
#: free when asked and is not at its restart; it waits like the others instead of
#: failing the run. "resume-unknown" (no answer yet) waits as well. Sixth change
#: (review of aa0626851): since the third change a run may go back to an account
#: used before, so the 10-minute spacing alone no longer keeps two spent accounts
#: from alternating. What does: an account that reported running out is no target
#: until its reset passes or a later reading shows quota. Before stopping on that
#: (or paying for an API key), claude's old readings are asked for once more. A
#: target found spent before the credentials moved gives way to the next account.
#: Seventh change: where a pane may stay behind (claude's
#: automatic restart switch), one that is working, or whose window has not
#: answered in 30 s (or is gone), holds back only itself, and is moved by nothing
#: else while it waits; before, it held every pane for up to
#: 30 minutes and then cancelled the switch. Other CLIs still wait as before, and a
#: switch cancelled on that wait is told about at once. Eighth change:
#: an account that could not be switched to gives way to
#: the next one, each once a run; with none left the run stops, says so, and pays
#: for no API key (not every subscription is spent). A run goes on by itself only
#: while it is open, automatic is on and nobody switched meanwhile. Ninth change
#: (review of b5432b90e): with no reset known, a report of running out counts for
#: five hours, never for another window's reset, and the account then comes after
#: every other. The wait for new readings ends when each account asked about has
#: answered, and is up to four minutes where an API key would be paid for next.
#: Tenth change (the user-facing wording): the stuck notice also says whether
#: every account ran out, when the first is back and which accounts are meant;
#: a run that ends because the quota is back says nothing. No decision changes.
#: Eleventh change: claude uses no API key while any
#: subscription account is not known by its own reading to be spent; the run
#: stops and tells. Other CLIs have no such check, and going on by itself after
#: an account ran out, or after the spacing, can bring Codex to a key where
#: 0.2.59 stopped (review of 2ec50efc7, section 3). Its wait for new
#: readings ends early only on one that shows quota (review of 301441d7f). A
#: signed-out account counts as not known. And a run that ended by moving
#: its panes to another account no longer reminds that none was switched.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 dispatch
#: fix/follow-login-not-key-0260, item 1): an automatic switch never makes a
#: claude API key the active account (api_key_accounts.switch_targets); with
#: no login left the run goes to take_over, which has the checks, the login
#: policy among them. A run stopped because a login was not known to be out
#: looks again every LOOK_AGAIN_S (_look_again, _look_due) and goes on by
#: itself once it is. Codex keys, manual switches, detection, the ranking, the
#: budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (same branch): a run that
#: ended by moving its panes to another account ("api-key-takeover",
#: "folder-login-takeover") is no longer reminded about as if it were still
#: stopped. Every other reminder and the expiry are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (same branch): while the
#: active claude account is an API key the user chose, a pane still on the
#: spent account does not join it unasked. A run for that account
#: (api_key_accounts.move_left_behind) and a held pane that answered
#: (_follow_deferred) reopen it on a login with confirmed quota, or on the key
#: once every login is known to be out, announced as charged; otherwise it
#: stays and is looked at again every LOOK_AGAIN_S. When the user's switch
#: settles, panes it did not reopen get a run of their own
#: (_take_up_left_behind); panes that switch is still to reopen are left to
#: it. The active account is never changed by this. Runs with a login active,
#: codex and the user's own switches are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (same branch):
#: candidates() marks a claude account whose login could not be read just now
#: ("loginUnread"), unless its reading says it is spent. It still reads as signed out, so no switch goes to it; only
#: the choice of an API key asks for the mark, and waits. Ranking, exclusions,
#: the budget and the swap are unchanged, and other agents have no such mark.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 decision of
#: 12-25, same branch): while the wait above is for a claude login that cannot
#: be read (a locked keychain), the accounts are looked at every LOOK_AGAIN_S
#: for LOOK_UNREAD_AFTER_S, then every LOOK_UNREAD_S, because each look reads
#: the keychain. The next run goes on at that pace; once the login can be read
#: it starts over. A held pane whose window asks every two seconds no longer
#: ranks the accounts at every question while the active account is a claude
#: key, only when its look is due. Other waits, the ranking, the budget and the
#: swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 decision of
#: 12-25, same branch): a completed sign-in brings the look of every waiting
#: run forward to LOOK_AGAIN_S from now (look_soon). When no run waits it does
#: nothing.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 decision of
#: 12-25, same branch): panes that start and may have to use the API key share
#: one ranking for START_RANKING_S (candidates_for_start), dropped at once by
#: an account switch, a completed sign-in or a usage reading. Every decision to
#: switch still ranks anew (candidates).
#: quota_failover was updated deliberately in 0.2.60 (same branch): a shared
#: ranking that was cancelled is made again (candidates_for_start). No switch
#: decision changes.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 decision of
#: 12-25, same branch): a shared ranking that leads to the API key is used only
#: while login_signs still says the same; otherwise the accounts are ranked
#: again. No switch decision changes.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 decision of
#: 12-25, same branch): after a takeover the run keeps looking for panes that
#: still follow the spent login and moves them by the same rules and spacing;
#: the user is told once when one has to wait.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 decision of
#: 12-25, same branch): once the user takes new panes off the key a takeover
#: chose, or switches accounts, no run goes back to the key until the active
#: account has had quota again. Kept in the store, so a restart keeps it.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 decision of
#: 12-25, same branch): on_manual_switch also clears the API key an automatic
#: takeover chose for new panes, as the usage badge already did, so no pane
#: opens on it after the user switched accounts. No switch decision changes.
#: quota_failover was updated deliberately in 0.2.60 (same branch): when the
#: claude accounts cannot be read at all, the run stops on "no-candidate" and
#: looks again every LOOK_AGAIN_S, instead of failing and staying open. Other
#: agents are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (same branch): the user's
#: own switch from a quota notice (_commit, not automatic) clears that key the
#: same way (_leave_key). An automatic switch does not, and no switch decision
#: changes.
#: quota_failover was updated deliberately in 0.2.60 (same branch): while the
#: active claude account is a key the user chose, a run for a spent login also
#: moves the panes fixed to it (_panes_left_on, fixed=True; never one on
#: another host or in a container). The window no longer puts those on the
#: active account itself then. With a login active nothing changes.
#: quota_failover was updated deliberately in 0.2.60 (same branch): a claude
#: account a run already tried is a candidate for it again once AUTO_MIN_GAP_S
#: has passed (_tried, tried_at); before that it is still "tried". The budget
#: spaces the swap itself as before, and other agents' tried accounts never
#: come back within a run.
#: quota_failover was updated deliberately in 0.2.60 with the same rule for a
#: second try: begin_switch asks _tried too, so an account whose spacing has
#: passed is really tried again instead of ending the run as already tried.
#: quota_failover was updated deliberately in 0.2.60 (user, 2026-12-25,
#: question H-2 item 15-2: other CLIs also use a key only when every
#: subscription is known to be out) for the CLIs whose key is switched to like
#: a login: _require_eligible, asked when an automatic
#: switch is proposed and again before it commits, refuses a key while a login
#: may have quota (api_key_accounts.key_must_wait), and the run looks again
#: every LOOK_UNREAD_S. A switch the user asks for, one to a login, and a run
#: with no key open to automatic switching are as before.
#: quota_failover was updated deliberately in 0.2.60 (review of the whole line):
#: _look_due leaves a run alone once the user cancelled its switch. After a
#: takeover it had taken that run up again, so the same switch was offered again
#: about ten minutes later, or the pane went to the key once every login was out.
#: Every other stop is looked at as before.
#: quota_failover was updated deliberately in 0.2.60 (merge of the two lines
#: above, final decision of 12-25): one rule for every automatic way to an API
#: key (api_key_accounts._not_known_out). Every subscription account not
#: surely spent (known_spent: its last reading says so, or it reported running
#: out and the reset is known and ahead) holds the key back: signed out,
#: unreadable, being signed in and tried without an answer among them, and so
#: does an account that could not be switched to. A ledger stamp alone is not
#: enough. This replaces what the eleventh change says of other CLIs.
#: quota_failover was updated deliberately in 0.2.60 (final decision of 12-25,
#: same branch): what a pane shows is enough to switch to another subscription,
#: as before, but an API key is paid for only on a reading or on the pane's own
#: log ending a turn with that error (_own_word), never for one model's limit.
#: CLIs other than claude use no key where 0.2.59 stopped: after the next
#: account ran out too, after the spacing, or when a target ran out before the
#: switch (no_key). Their run looks again once, for a login only (_look_again),
#: and once more after a completed sign-in. A codex login that could not be read
#: is read again and is not "signed out" (_reread_slots). The built-in account
#: does not hold a key back when nobody ever signed in to it (_never_signed_in).
#: A report of a CLI with no declared message, and an automatic switch given up
#: before the credentials moved, are told about at once.
#: quota_failover was updated deliberately in 0.2.60 (merge of the follow-up of
#: the automatic switch line into the paid key line): only comments changed on
#: that side, so the behavior is the one described above.
#: quota_failover was updated deliberately in 0.2.60 (same line): the stop
#: notice names an account that kept the API key from being used, so an account
#: whose reading shows quota is left out of heldSlotIds.
#: quota_failover was updated deliberately in 0.2.60 (same line): the stop
#: notice does not name an account that was removed since.
#: quota_failover was updated deliberately in 0.2.60 (same line): a pane of
#: another CLI than claude that runs out while the user's API key is the active
#: account stays and the user is told; the run closed without a word before.
#: quota_failover was updated deliberately in 0.2.60 (same line): when another
#: login still has quota, that pane's stop has a reason of its own, so that the
#: notice no longer says there is no account to switch to.
#: quota_failover was updated deliberately in 0.2.60 (design of 12-25, same
#: line): a sign-in is under way from the opening of its pane until that
#: terminal is gone and its login was taken over (note_sign_in,
#: settle_sign_ins), kept across restarts. Meanwhile no API key is used,
#: whichever account it is and also when this cannot be stored. After it, what
#: was known of the account before counts no more: its reading (_reading), what
#: its CLI reported, the ledger's stamp and that the run tried it; a pane whose
#: CLI started earlier no longer speaks for it. Only runs of the same CLI look
#: again with the key allowed (look_soon). The stop notice says whether an
#: account is being signed in to, signed out or could not be read.
#: quota_failover was updated deliberately in 0.2.60 (decided 12-25, same
#: line, in place of storing the sign-ins): what was known before Navide started
#: is no evidence for an API key (_read_spent, _own_word). An account spent by
#: nothing else is tried once before the key (_offer_last, only with a key open
#: to automatic switching); the ranking is the same for everyone else.
#: quota_failover was updated deliberately in 0.2.60 (decided 12-25, same
#: line): only the reason named in the notice. An account whose sign-in cannot be
#: read is not called signed out because it was out before Navide started, and
#: quota reading switched off has a sentence of its own (_key_held_by).
#: quota_failover was updated deliberately in 0.2.60 (decided 12-25, same
#: line): with quota reading off the built-in account is not named as signed out
#: in the notice (_key_held_by). Whether a key is used is unchanged.
#: quota_failover was updated deliberately in 0.2.60 (decided 12-25, same
#: line): when panes are moved to an API key, their direct chats are told that
#: it charges (_move_to_current calls failover_notice.panes_moved after the
#: windows were told). Which account is used, and when, is unchanged.
#: quota_failover was updated deliberately in 0.2.60 (12-26, same line): the
#: import the stop notice's broadcast needs, lost in the sign-in change, is back
#: (_notify_stuck). Without it no window was told that a switch had stopped.
#: quota_failover was updated deliberately in 0.2.60 (12-26, one-click account
#: switch): report() keeps no closed run for limit text a resumed conversation
#: only drew again (REPAINT_REASONS), and the store lists its newest rows
#: (recent_switches, read by cli_failover_state). Such a report was never
#: trusted; detection, ranking, the budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 decision of
#: 12-26, fix/quota-stale-reading-0260): a claude pane's limit text is no longer
#: set aside for a usage reading taken before the limit ended a turn of that
#: pane (errored_at, sent by the window), because a reading lags the limit by
#: minutes and nothing switched meanwhile. A report without errored_at, one
#: whose turn ended before the reading or the last switch, and the 180 s after
#: a switch or a pane's start are judged as before. Candidates, the budget and
#: the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (12-26, same branch,
#: review): a report with errored_at only moves panes to another login. It is
#: not kept as the CLI's own word (_said), and the run asks for new readings
#: once more when the account reads 100 % (Incident.early), so an API key is
#: used no earlier than before: the reading decides, after the same wait. Runs
#: opened without errored_at are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 decision of
#: 12-26 05:22, same branch), in place of the note above: a report with
#: errored_at only moves the pool from one login to another. It opens a run
#: only while the pane's own log holds that error and another login is read to
#: have quota (_login_to_go_to); otherwise it is refused and nothing is noted,
#: asked for or told. That run never asks for readings nor reaches an API key,
#: and is over when it stops (Incident.early), unless the user cancelled it: a
#: cancelled run stays open and stopped. When a key is used is as before.
#: quota_failover was updated deliberately in 0.2.60 (12-26, panes nothing was
#: said in): a window may answer that such a pane comes back as a new
#: conversation (resume.fresh), only in an automatic switch of a CLI whose
#: accounts each have their own folder (_may_defer). It then moves with the
#: others instead of being left behind for good, and its restart needs no
#: session id. When a switch happens, where to, and what it costs are as before.
#: quota_failover was updated deliberately in 0.2.60 (開發指揮-2 dispatch
#: fix/session-drift-claim-0260): a pane answering session-drifted (a newer
#: conversation goes on without it) is deferred like one answering
#: permission-pending, so it stays on its account and the others switch, on a
#: switch the user asked for too; before, that answer would have cancelled the
#: run. Once it has caught up it follows alone; after a manual switch that does
#: not depend on the automatic policy. permission-pending on a manual switch,
#: busy and input-pending handling, ranking, the budget and the swap are
#: unchanged.
#: And again (開發指揮-2 dispatch, 12-26: no one pane cancels a switch): a Claude
#: pane answering input-pending, refused, no-session or not-resumable, or ready
#: without the proof a restart needs (resume-data-missing, idle-unverified), is
#: left on its account the same way, its text untouched, instead of cancelling
#: the run, on a switch the user asked for too; permission-pending is left the
#: same way on a switch the user asked for (Navide指揮, 12-26), as it already was
#: on an automatic one, and its prompt is not answered for them;
#: an automatic switch cancelled because nobody answered in time is tried again
#: by itself, 60 s later and less often each time, unless the user decided
#: otherwise. Busy handling, ranking, the budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (開發指揮-2 dispatch
#: fix/follow-running-0260): a restarted pane may report another conversation
#: than the prepared one when its own record says it was moved from that one to
#: this one (_went_on), so a switch that took it on to its newer conversation
#: can settle. Any other difference is refused as before; detection, ranking,
#: the budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (開發指揮-2 dispatch 12-26,
#: merge of the two lines above): which pane may stay behind alone goes by its
#: reason (_may_defer). At work or not answering: on an automatic switch only;
#: the user's own switch waits for a pane at work, background work included. A
#: pane nothing was said in moves with the user's own switch too. Not known to
#: resume ("resume-unknown") stays behind on both. A switch nobody answered in
#: time is told about once, not at each later try. Ranking, the budget and the
#: swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (12-26, same branch,
#: review): a report with errored_at is refused as well when the error is not
#: newer than the account's own reading here (_login_to_go_to). Only the window
#: compared the two, and its copy of the reading can be older. Runs opened
#: without errored_at, and when a key is used, are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (開發指揮-2 dispatch 12-26,
#: fix/key-after-switch-as-0259-0260): until the user decides
#: (api_key_accounts.KEY_USED_PAST_0259, off), a claude run that 0.2.59 had ended
#: goes on to logins only, never to an API key (_key_stops_here): one on an
#: account an earlier run switched to, one tried again after the spacing, a
#: refused target or no answer, and one whose takeover left panes behind. A new
#: run may use the key as before. Other CLIs, ranking, detection, the budget and
#: the swap are unchanged.
#: The same, for the runs a review found missing (12-26): the panes left behind
#: after the user made a key active follow it only on a report of their own,
#: not when a run chains, waited for the spacing or was opened by the end of
#: that switch (Incident.unasked), and a run that waited for the accounts or
#: for new readings within the spacing uses no key later. Panes fixed to the
#: spent account still go there, as the window did in 0.2.59.
#: The same (12-26, second review): with a key active, the reading of a pane
#: fixed to the spent account speaks for that pane alone; the panes that follow
#: the active account go to the key only on a report of their own.
#: quota_failover was updated deliberately in 0.2.60 (Navide指揮 decision,
#: 開發指揮-2 dispatch fix/quota-notice-0260: a spent account under the "notify"
#: policy was told to nobody for six hours): _watch_stuck also runs the STUCK_*
#: clock for an incident that only waits under that policy (_spent_only), and
#: tells it once at the start; its reminders end after SPENT_REMINDERS_MAX,
#: the incident stays open until a recovery or a switch. The quota_failover.stuck event carries
#: spent, resetsAt and reportedPaneIds, and for an incident no pane reported
#: paneIds are the panes on the spent account (_panes_by_account). One running
#: out is told once however many incidents name it (_spent_told, _ran_out,
#: _tell_spent) and has one clock for its reminders (_reminders_due); about says
#: whose chats a notice is for, and accounts lists what it may name
#: (_spent_accounts). A chat that heard one less than SPENT_NOTICE_GAP_S ago
#: hears the next when that is over (_hold_notice, _tell_held). Every switch given up on
#: is told at once, whatever the reason, and starts the account's notices over
#: (_given_up, _tell_given_up, _round); what waited is looked at again before it goes
#: (_still_so, by the run of its own pool of accounts or by the pane a switch left behind), and one that did not go is tried SPENT_RETRIES_MAX times more. Detection, ranking,
#: the budget, the swap, when a run stops or expires under the automatic policy
#: and every default are unchanged.
#: Merged in 0.2.60 (開發指揮-2 dispatch merge/quota-extras-0260: the notices of
#: fix/quota-notice-0260 into the switch line). Both lines tell of a stop at
#: once; one stop is told once now (_tell_stopped goes through _tell_given_up
#: when a switch was given up on; a later try of the same stop says nothing). A
#: chat that heard an account ran out hears of the stop again when its cause
#: changed (_notify_stuck, "cause"). _ran_out of the notice line is _note_told
#: here: this line keeps the reports of running out under that name. Detection, ranking,
#: the budget, the swap, the API key and when a run stops are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (assigned 2026-12-25,
#: fix/cancel-wait-on-recovery-0260: a switch went on waiting for its panes
#: after the spent account had quota again): observe_usage also closes a run
#: as "outgoing-recovered" while its automatic switch waits for panes, when
#: the window that ran out -- the one read highest in the run (Incident.peaks),
#: a single model's included -- is read below NEAR_SPENT_PCT. A commit that has
#: begun, a switch the user asked for, and a window not read are left as they
#: were. Detection, ranking, the budget and the swap are unchanged; a comment
#: at NEAR_SPENT_PCT says that nothing which starts a switch reads it.
#: In the 0.2.60 switch line it leaves a run opened on a pane's report alone
#: until a reading confirms the account ran out (Incident.early), as closing a
#: stopped run already did.
#: quota_failover was updated deliberately in 0.2.60 (開發指揮-2 12-25 19:02:
#: a pane restarting on its new account when the window's connection drops must
#: come back, without loosening the owner check): hand_on_restart records the
#: new connection as the owner of a restart the old one was entitled to, for
#: the same pane and start only. validate_restart_spawn, detection, ranking,
#: the budget and the swap are unchanged.
#: Merged in 0.2.60 (開發指揮-2 dispatch merge/quota-extras-0260): the notices
#: above and the two changes before this one, both kept as they were.
#: And in 0.2.60: which panes the commit waits for (_pane_busy): a turn still open, or
#: activity newer than the window's answer. A finished turn no longer counts for
#: what was recorded after it. The 30-minute ceiling, ranking, the budget, the
#: swap and every default are unchanged.
#: usage_service in the merged 0.2.60 (開發指揮-2 dispatch merge/0.2.60-combined):
#: the two 0.2.60 changes above, the unread accounts and the claude sign-in
#: watch, came from two lines and are both in; neither line had this digest.
#: quota_failover was updated deliberately in 0.2.60 (follow-up of the fourth change above):
#: a report from a pane on an account other than the active one joins the open
#: run of that one only under the automatic policy, whose run moves that pane
#: too. Under "notify" and "off" nothing moves it, so the user has to hear of
#: that account as well: it gets a run of its own. A switch under way still
#: takes the report in, whatever the policy. state() also names the account in
#: use when that ran out too (currentSlots), so a switch offered on such a run
#: leaves from there; with quota left it is not named, and begin_switch asks
#: again and refuses that switch (one back to where a run left from goes on).
#: Detection, ranking, the budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (16dd4a1bc): which panes
#: a switch waits for (_pane_busy, asks). A turn is open while Claude's own
#: question box waits, so such a pane held the switch until it was cancelled
#: after 30 minutes. When the window says the pane stands on that question,
#: untouched, its open turn no longer counts; anything newer than the window's
#: answer still does. A window that does not say so is read as before. The
#: 30-minute ceiling, detection, ranking, the budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 for two panes on one
#: conversation: settle takes a pane reported failed as "open-elsewhere" (its
#: CLI has ended and another pane runs the conversation) as back, instead of
#: stopping the run for it. Every other failure stops it as before; detection,
#: ranking, the budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (merge of
#: fix/switch-rebuild-race-0260 and fix/quota-auto-after-open-0260), two changes:
#: a pane the user's own switch restarted first ("restarted-elsewhere") settles
#: as back, a restart refused only for starting before the commit says so
#: (started-before-commit), and a switch left open for a retry is closed when
#: the pool moves again (_retire_failed_resumes); set_policy, on turning
#: automatic on, gives a run still on "detected" the attempt it never had, or
#: closes it when its account is back (_still_out). Detection, ranking, the
#: budget and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 for new panes left on
#: what a takeover chose (user's choice, 2026-12-28): when the active account
#: reads quota again and its CLI does not say otherwise, observe_usage drops
#: that choice (_drop_takeover_default) and tells the windows; the user's own
#: choice stays. The run remembers where it moved the panes (moved_as), as the choice
#: no longer says so. When a key may be used, detection, ranking, the budget
#: and the swap are unchanged.
#: quota_failover was updated deliberately in 0.2.60 (_never_signed_in only):
#: usage filed under no known account no longer says somebody signed in to the
#: built-in account. One turn read after its pane closed, or a CLI run outside
#: of Navide, kept the key back for good once every login was out. Every other
#: trace of a login, and every other condition for a key, is unchanged.
MAIN_DIGESTS = {
    "usage_service": (
        "ceeddc99dcbd1327a0b666f956a2e03eca22fdc4cf5ddedd46be9f0aa5a2db83", D7_LOGIN_FUNCTIONS,
    ),
    "quota_failover": (
        "524fdd9c131ad5635345a744c180ce8e16080408909cd912829cc67040bd2029", frozenset(),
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
