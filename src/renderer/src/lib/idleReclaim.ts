/**
 * Whether a CLI pane may have its process reclaimed for memory.
 *
 * An idle CLI never gives back what it allocated — a claude process holds
 * 200-300MB of GPU slabs for as long as it lives, whether or not anyone is
 * talking to it. Reclaiming ends the process and leaves the pane as the same
 * click-to-resume placeholder a restart shows, so the cost is one resume and
 * the saving is the whole process.
 *
 * That trade is only acceptable while the user loses nothing they did not
 * choose to lose, which is what this file decides. It is a pure function over a
 * snapshot so every "no" is testable on its own: the reasons are the interesting
 * part, not the yes.
 */
import { composerOwner, isDraftLength } from './claudeComposer'
import { PROMPT_ROW, PROMPT_RULE } from './paneAnswerKeys'

/** Everything the decision reads, flattened out of App.vue's pane state. */
export interface ReclaimCandidate {
  /** False for a pane that is already a placeholder — nothing to reclaim. */
  realized: boolean
  /** A restore in flight; its process is on the way in, not idle. */
  restoring: boolean
  /** The pane the user is looking at. Reading a long answer is using it. */
  focused: boolean
  /** Empty when the conversation cannot be resumed — then this would be a
   *  permanent close nobody asked for. */
  resumeSessionId: string
  rebuilding: boolean
  loopActive: boolean
  /** 'ready' once the CLI is up. 'failed' means its start ended without a
   *  CLI (refused as 'ended'); anything else means work the user started is
   *  still running. */
  preparationStatus: string
  injectionStatus: string
  spawnReportPending: boolean
  /** False when the pane has no live TerminalPane ref to ask. */
  hasRef: boolean
  /** 'idle' | 'running' | 'awaiting' | … — the pane's own badge state. */
  displayStatus: string
  /** A turn the CLI reported starting and has not reported ending (a vendor
   *  whose turn end is reported, not inferred from silence). The badge reads
   *  idle after seconds without output, so a long, quiet turn — one tool call,
   *  a pane too small to repaint — looked idle and was reclaimed mid-turn. */
  turnInFlight: boolean
  /** Typed but unsent text. It lives only in the CLI's input line. Built from
   *  reclaimDraftHeld, not the delivery gate's hasDraft alone: that one stops
   *  counting a minute after the last key, long before any sweep acts. */
  hasDraft: boolean
  /** Newest of (agent output, user keystroke). 0 when neither ever happened. */
  lastTouchedAt: number
  /** The manager pipeline is scraping this pane's buffer for its next
   *  dispatch. It sits idle and unfocused for as long as its workers take. */
  managerRouting: boolean
  /** The pipeline's cross-stage ("global") Manager router is live and this is
   *  the Manager pane it reads. Separate from managerRouting: the global
   *  Manager lives in ONE stage and the per-stage router that owned it is
   *  disposed the moment that stage ends, while the global router keeps reading
   *  it for the whole run. */
  globalManagerRouting: boolean
  /** A stage watcher is polling this pane for its completion sentinel. */
  stageWatched: boolean
  /** Undelivered cross-pane messages are queued for it. */
  hasQueuedMessages: boolean
  /** A newer conversation goes on without it: kept by the reclaims nobody asked for. */
  sessionDrifted?: boolean
}

/** Why this pane is not reclaimable, or null when it is. */
export type ReclaimBlock =
  | 'not-realized'
  | 'session-drifted'
  | 'restoring'
  | 'focused'
  | 'no-resume-id'
  | 'rebuilding'
  | 'loop-active'
  | 'ended'
  | 'preparing'
  | 'injecting'
  | 'spawn-report-pending'
  | 'no-ref'
  | 'manager-routing'
  | 'global-manager-routing'
  | 'stage-watched'
  | 'has-queued-messages'
  | 'not-idle'
  | 'mid-turn'
  | 'has-draft'
  | 'never-touched'
  | 'too-recent'

export function reclaimBlockedBy(
  pane: ReclaimCandidate,
  thresholdMs: number,
  now: number
): ReclaimBlock | null {
  if (!pane.realized) return 'not-realized'
  if (pane.restoring) return 'restoring'
  if (pane.focused) return 'focused'
  if (!pane.resumeSessionId) return 'no-resume-id'
  if (pane.rebuilding) return 'rebuilding'
  if (pane.loopActive) return 'loop-active'
  // Its CLI failed to start or has exited: nothing is starting up, and the
  // tool that brings it back is rebuild. Checked before 'preparing', which a
  // failed start also never leaves.
  if (pane.displayStatus === 'error' || pane.displayStatus === 'exited'
    || pane.preparationStatus === 'failed') return 'ended'
  if (pane.preparationStatus !== 'ready') return 'preparing'
  if (pane.injectionStatus === 'pending') return 'injecting'
  if (pane.spawnReportPending) return 'spawn-report-pending'
  if (!pane.hasRef) return 'no-ref'
  // The three below are all the same shape: something OUTSIDE the pane is
  // holding on to it. Every guard above this point reads the pane's own state,
  // which is why these were missing — a pane can be idle by every measure it
  // knows about itself and still be the thing another subsystem is waiting on.
  //
  // They sit above the idle check because none of them is about idleness: the
  // reclaim is wrong here however long the pane has been quiet, and the reason
  // the caller logs should name who was holding it.
  //
  // `resumeContinueAvailable` was a fourth here and was WRONG. It looks like the
  // same shape — a pane parked at the prompt, waiting for the user to press
  // Continue — but the offer is not lost by reclaiming: the realize path sets
  // the flag again whenever it resumes, which it always does for a reclaimed
  // pane (its saved record carries the session id). Nothing was protected, and
  // the flag has no expiry, so every pane opened once after a restart and then
  // left alone became permanently unreclaimable — the exact population this
  // feature exists to reclaim. Do not add it back without an expiry.
  //
  // The manager reads this pane's buffer to route the next dispatch. Its ref
  // goes with the reclaim, so the router silently reads '' forever after.
  if (pane.managerRouting) return 'manager-routing'
  // The cross-stage Manager. managerRouting cannot see it: the global Manager
  // sits in stage 01 and that stage's router is disposed when the stage ends,
  // and in manager mode it has no watcher either — so from stage 02 on it was
  // reclaimable while still being the pane every worker's ASK/REPORT is routed
  // through. Reclaiming it made globalManagerPaneId() return null (it requires
  // `realized`) and globalManagerRouterScan() bail on its first line, with no
  // log. Tied to the router actually being live, so a completed or aborted run
  // releases the pane instead of blocking it forever.
  if (pane.globalManagerRouting) return 'global-manager-routing'
  // A stage watcher polls this pane for its completion sentinel, and nothing
  // rebuilds one: realize skips role injection, which is where watchers start.
  // The stage would wait on a slot that can no longer report.
  if (pane.stageWatched) return 'stage-watched'
  // Queued messages are failed as 'pane-closed' the moment the CLI goes, and
  // their senders are told the pane closed — which it did not.
  if (pane.hasQueuedMessages) return 'has-queued-messages'
  // 'awaiting' is the CLI holding a question open. That pane is idle by every
  // timing measure and is the single worst one to take away.
  if (pane.displayStatus !== 'idle') return 'not-idle'
  if (pane.turnInFlight) return 'mid-turn'
  if (pane.hasDraft) return 'has-draft'
  // No signal at all is not evidence of age — leave it alone rather than treat
  // it as infinitely old.
  if (!pane.lastTouchedAt) return 'never-touched'
  if (now - pane.lastTouchedAt < thresholdMs) return 'too-recent'
  return null
}

/** How long a draft that cannot be checked against the screen keeps its pane.
 *
 *  Where no input box can be read (any CLI but Claude Code, or a Claude screen
 *  with no box located), the tracker is all there is, and it can be wrong in a
 *  way nothing corrects: menu answers that never cleared it (`y`, `y`, `y`
 *  piling up when the prompt's end was not seen), or a line the CLI consumed
 *  some other way. Held forever, such a pane would never be reclaimed. Four
 *  hours outlasts any real pause over a half-written line — a lunch break, a
 *  long meeting — while a wrong guess costs one resume at most a few hours
 *  late instead of the pane for good. */
export const UNVERIFIED_DRAFT_HOLD_MS = 4 * 60 * 60_000

type StyledRow = { runs: { text: string; style: string }[] }
/** Whether the box holds more than the CLI's own suggestion, drawn dim but for the
 *  cursor's cell. Yes when it cannot be told: a pane kept costs less than a line lost. */
function boxTyped(rows: StyledRow[]): boolean {
  const lines = rows.map((row) => row.runs.map((run) => run.text).join(''))
  const top = lines.map((line, at) => PROMPT_ROW.test(line) && PROMPT_RULE.test(lines[at - 1] ?? '')).lastIndexOf(true)
  if (top < 0) return true
  const end = lines.findIndex((line, at) => at > top && PROMPT_RULE.test(line))
  const drawn = rows.slice(top, end < 0 ? undefined : end).flatMap((row) => row.runs)
    .filter((run) => !run.style.includes('opacity:0.5')).map((run) => run.text).join('')
  return drawn.replace(/[│❯>\s]/g, '').length > 1
}

/** Whether a pane still holds a line the user typed and has not sent, for the
 *  has-draft guard.
 *
 *  - `draft`: what the pane tracked the user typing (useTerminal's draftText,
 *    which does not expire);
 *  - `box`: Claude Code's input box as the screen shows it, or null when there
 *    is none to read (another CLI, or no box located);
 *  - `navideTypedLast`: Navide typed into the pane after the user's last key,
 *    which makes a collapsed paste in the box Navide's own;
 *  - `lastKeyAt`: the user's last key, 0 if never.
 *
 *  The delivery gate's hasDraft cannot be used here: it expires a minute after
 *  the last key, and the sweep acts only 15+ minutes after it, so by the time a
 *  pane was old enough it never held.
 *
 *  Where the box can be read it decides, the way the delivery gate reads it
 *  (composerOwner): the user's line, or a collapsed paste of theirs — whose
 *  content is not on screen and which may have left nothing in the tracker. So
 *  does what no longer reads as their line: words around a paste, an image, or
 *  a line edited in the middle. Reclaimed, none of it could be put back.
 *  Otherwise the tracked line counts when it is longer than a single-key
 *  answer, for UNVERIFIED_DRAFT_HOLD_MS after the last key, or with `keepOld`
 *  however long ago that was. */
export function reclaimDraftHeld(input: {
  /** The screen's rows as drawn; empty when they cannot be read. */
  styledRows?: () => StyledRow[]
  /** Taken over after a reload: no tracker heard its line. */
  reattached?: boolean
  draft: string
  box: string | null
  navideTypedLast: boolean
  lastKeyAt: number
  now: number
  keepOld?: boolean
}): boolean {
  const { draft, box } = input
  if (box !== null) {
    if (!box) return false
    const owner = composerOwner(box, { draft, navideTypedLast: input.navideTypedLast })
    return owner === 'user' || owner === 'user-paste'
      || (owner === 'restored' && (/\[(?:pasted?\s*text|image)\b/i.test(box)
        || ((isDraftLength(draft) || !!input.reattached) && boxTyped(input.styledRows?.() ?? []))))
  }
  return isDraftLength(draft) && input.lastKeyAt > 0
    && (!!input.keepOld || input.now - input.lastKeyAt < UNVERIFIED_DRAFT_HOLD_MS)
}

/** Whether this pane is the one in front of the user.
 *
 *  Two ids, because neither on its own is the answer. `requested` is what was
 *  last asked to focus; `effective` is what resolveFocusedPane actually put on
 *  the stage, which differs whenever the request is null, names a minimized
 *  pane, or names one in another workspace. Reading only `requested` let the
 *  sweep reclaim the pane the user was looking at; reading only `effective`
 *  would drop the request the moment it pointed off-stage.
 *
 *  It lives here, next to the guard it feeds, because App.vue cannot be
 *  mounted in a test — a decision left inline there is one no test can run. */
export function focusedForReclaim(
  requested: string | null,
  effective: string | null,
  paneId: string,
): boolean {
  return requested === paneId || effective === paneId
}

/** reclaimBlockedBy for the timed sweep, with Settings → Resource limits'
 *  "also reclaim the focused pane after N hours".
 *
 *  Each workspace window keeps one pane focused, and the focus guard keeps that
 *  pane forever — commander panes sat idle for 12+ hours. `focusedThresholdMs`
 *  0 (the default) is today's rule. Otherwise a focused pane nobody has touched
 *  for that long is judged as if unfocused: only the focus guard is lifted, so
 *  a pane awaiting an answer, holding a draft or not resumable is still kept,
 *  and a pane with no signal at all is never taken as old. */
export function focusedReclaimBlockedBy(
  pane: ReclaimCandidate,
  thresholdMs: number,
  focusedThresholdMs: number,
  now: number
): ReclaimBlock | null {
  const stale = focusedThresholdMs > 0 && pane.lastTouchedAt > 0 && now - pane.lastTouchedAt >= focusedThresholdMs
  return unasked(pane, reclaimBlockedBy(pane.focused && stale ? { ...pane, focused: false } : pane, thresholdMs, now))
}

function unasked(pane: ReclaimCandidate, blocked: ReclaimBlock | null): ReclaimBlock | null {
  return blocked ?? (pane.sessionDrifted ? 'session-drifted' : null)
}

/** Threshold for a reclaim the user asked for by name.
 *
 *  Every other guard still applies — the focused pane, one awaiting an answer,
 *  one with unsent text and one that cannot be resumed are all still refused.
 *  Only the waiting is skipped, because a person pressing "reclaim now" has
 *  already answered the question the timer exists to answer. */
export const RECLAIM_NOW_THRESHOLD_MS = 0

/** Guard for a reclaim aimed at panes the user picked out one by one — the
 *  right-clicked pane, or the multi-selection.
 *
 *  The focus guard exists so nothing is taken from in front of the user
 *  without asking. Picking the pane is the asking, and multi-select hands
 *  focus to the last pane clicked, so keeping the guard here always dropped
 *  one of the selection. Every other guard still applies. */
export function namedReclaimBlockedBy(pane: ReclaimCandidate, now: number): ReclaimBlock | null {
  return reclaimBlockedBy({ ...pane, focused: false }, RECLAIM_NOW_THRESHOLD_MS, now)
}

/** Guard for the backend closing a stopped webhook run's pane that is still on
 *  a prompt nobody answered (ui.pane.reclaim with force).
 *
 *  The run is over and the prompt was already refused, so what keeps a pane
 *  in use — focus, the busy or awaiting badge, a turn in flight, unsent text —
 *  no longer counts. Every guard about the pane's record still applies: one
 *  that cannot be resumed, is being rebuilt or is still owed to something
 *  else stays, so the reclaim keeps its card. */
export function forcedReclaimBlockedBy(pane: ReclaimCandidate, now: number): ReclaimBlock | null {
  return reclaimBlockedBy(
    { ...pane, focused: false, displayStatus: 'idle', turnInFlight: false, hasDraft: false },
    RECLAIM_NOW_THRESHOLD_MS,
    now,
  )
}

/** Guard for "Reclaim anyway" pressed in a chat (ui.pane.reclaim with force
 *  "chat"), offered only for a pane refused for being on a menu or on screen.
 *
 *  Those two give way and nothing else: a menu only the user can answer would
 *  otherwise keep the pane for good, and the person pressing is the one who
 *  would have picked it out. A pane working, mid-turn, holding unsent text or
 *  queued messages, rebuilding or still owed to something is kept, as is one
 *  that cannot be resumed. */
export function chatForcedReclaimBlockedBy(pane: ReclaimCandidate, now: number): ReclaimBlock | null {
  return reclaimBlockedBy(
    { ...pane, focused: false, displayStatus: pane.displayStatus === 'awaiting' ? 'idle' : pane.displayStatus },
    RECLAIM_NOW_THRESHOLD_MS,
    now,
  )
}

/** The last reason the timed sweep logged for each pane it kept, so a pane
 *  kept for the same reason is logged once rather than every round.
 *
 *  `note` answers whether this reason, at this level, is news for the pane.
 *  The level is part of it, so a reason first kept as an info breadcrumb is
 *  written again as warn once the pane is past the threshold. not-idle and
 *  too-recent count as one reason, a pane in use: a busy pane flips between
 *  them every turn. `forget` drops a pane (reclaimed, or no longer blocked, so
 *  a later block is news again); `prune` drops every pane not in `liveIds`
 *  (closed). */
export function createReclaimSkipLog() {
  const last = new Map<string, string>()
  const key = (reason: ReclaimBlock, level: string): string =>
    `${reason === 'too-recent' || reason === 'not-idle' ? 'in-use' : reason}:${level}`
  return {
    note(paneId: string, reason: ReclaimBlock, level = ''): boolean {
      if (last.get(paneId) === key(reason, level)) return false
      last.set(paneId, key(reason, level))
      return true
    },
    forget(paneId: string): void {
      last.delete(paneId)
    },
    prune(liveIds: ReadonlySet<string>): void {
      for (const id of last.keys()) if (!liveIds.has(id)) last.delete(id)
    },
  }
}

/** Where a kept pane's entry goes. Every kept pane is recorded, so "why was it
 *  not reclaimed" always has an answer (0-2-54_155c0b n12). One quiet past the
 *  threshold (or never touched) and still kept goes to the ledger (warn). One
 *  in use (too-recent, not-idle) or not yet due is a breadcrumb (info) in the
 *  window's own buffer: every busy pane passes through those each turn, and in
 *  the ledger they would bury the entries that matter. */
export function reclaimSkipLevel(
  reason: ReclaimBlock,
  lastTouchedAt: number,
  thresholdMs: number,
  now: number,
): 'warn' | 'info' {
  if (reason === 'too-recent' || reason === 'not-idle') return 'info'
  return lastTouchedAt === 0 || now - lastTouchedAt >= thresholdMs ? 'warn' : 'info'
}

/** "idle-sweep: kept rB — focused; idle 42 min, threshold 15 min" for a
 *  reclaim.skipped entry; `source` names the reclaim that kept it. Names,
 *  reasons and times only: no screen or draft text. */
export function describeReclaimSkip(
  label: string,
  reason: ReclaimBlock,
  lastTouchedAt: number,
  thresholdMs: number,
  now: number,
  source = 'idle-sweep',
): string {
  const idle = lastTouchedAt > 0 ? `${Math.floor((now - lastTouchedAt) / 60_000)} min` : 'never touched'
  return `${source}: kept ${label} — ${reason}; idle ${idle}, threshold ${Math.round(thresholdMs / 60_000)} min`
}

/** Lower bound on the configured threshold, so a bad stored value cannot turn
 *  the sweep into "reclaim as soon as it stops typing". */
export const IDLE_RECLAIM_MIN_MINUTES = 15
export const IDLE_RECLAIM_DEFAULT_MINUTES = 30

/** The stored value that means "no timed reclaim, however long a pane sits".
 *
 *  A sentinel rather than a number because every number in this setting is a
 *  duration the floor clamps: '0' does not mean off, it means 15 minutes. The
 *  same word the resume-behavior select already uses for the same idea. */
export const IDLE_RECLAIM_NEVER = 'never'

/** The stored on/off switch of the timed sweep (`agentTeam.idleReclaim`).
 *
 *  On unless explicitly off, like the other reclaim switches. The Settings
 *  toggle writes '1'/'0', but ui.settings.set from an agent or a script writes
 *  JSON booleans: reading only '1' as on turned a stored `true` into "off" and
 *  stopped the sweep in every window that loaded it. */
export function idleReclaimSwitchOn(raw: unknown): boolean {
  return !(raw === false || raw === 0 || raw === '0' || raw === 'false')
}

/** Whether the stored threshold switches the timed sweep off entirely. */
export function idleReclaimDisabled(stored: string): boolean {
  return String(stored).trim().toLowerCase() === IDLE_RECLAIM_NEVER
}

export function idleReclaimThresholdMs(stored: string): number {
  // The callers that matter check idleReclaimDisabled first and never sweep.
  // Answering with an unreachable threshold rather than a fallback duration
  // means a caller that forgot still reclaims nothing, instead of quietly
  // reclaiming on the 30-minute default the user just switched off.
  if (idleReclaimDisabled(stored)) return Number.POSITIVE_INFINITY
  // String(): a JSON number from ui.settings.set must not throw in the sweep.
  const parsed = Number.parseInt(String(stored), 10)
  const minutes = Number.isFinite(parsed)
    ? Math.max(parsed, IDLE_RECLAIM_MIN_MINUTES)
    : IDLE_RECLAIM_DEFAULT_MINUTES
  return minutes * 60_000
}

/** Guard for the memory auto-reclaim (plan mac-1129_572d9a, S2).
 *
 *  The backend decides when memory is short enough to act; this decides which
 *  panes may go, on the same terms as the timed sweep with the user's
 *  idleMinutes as the threshold. The focused pane is always kept. Anything but
 *  a positive number of minutes reads as one minute, never as "now". */
export function autoReclaimBlockedBy(pane: ReclaimCandidate, idleMinutes: number, now: number): ReclaimBlock | null {
  return unasked(pane, reclaimBlockedBy(pane, autoReclaimThresholdMs(idleMinutes), now))
}

/** Guard for the reclaim of a finished pipeline stage's panes. */
export function stageReclaimBlockedBy(pane: ReclaimCandidate, now: number): ReclaimBlock | null {
  return unasked(pane, reclaimBlockedBy(pane, RECLAIM_NOW_THRESHOLD_MS, now))
}

const TALK_HOLD_MS = 30 * 60_000
/** The least idle time before the timed sweep or the live-CLI limit takes a pane: an hour with
 *  a chat bound, half an hour after it and another pane last wrote (it may wait for an answer).
 *  0: the user's own time alone. Not for memory pressure. */
export function heldIdleMs(chatBound: boolean, lastTalkAt: number | null, now: number): number {
  if (chatBound) return 60 * 60_000
  return lastTalkAt !== null && now - lastTalkAt < TALK_HOLD_MS ? TALK_HOLD_MS : 0
}

/** The memory auto-reclaim's threshold for the user's idleMinutes. */
export function autoReclaimThresholdMs(idleMinutes: number): number {
  return (Number.isFinite(idleMinutes) && idleMinutes >= 1 ? idleMinutes : 1) * 60_000
}

/** What the backend found below a pane's CLI (`pane.reclaim_probe`,
 *  reclaim_guard.py): `work` is what the CLI started and is still running — a
 *  background shell and everything under it — `alive` every live process
 *  below it. Each lists at most ten, command lines already redacted. */
export interface ReclaimProbe {
  probe_ok: boolean
  work: { pid: number; command: string }[]
  alive: { pid: number; command: string }[]
  work_count: number
  alive_count: number
  /** No live session under the pane's ids: its CLI has ended. */
  no_session?: boolean
  /** Seconds since its PTY last printed, by the backend's clock. */
  output_idle_s?: number | null
  /** It sent another pane a message nothing has answered yet (reply_wait.py). */
  awaiting_reply?: boolean
  /** Memory is short: a round takes a pane that awaits a reply too. */
  memory_short?: boolean
}

/** Lines of the screen's bottom read for the shell hint below. */
export const RECLAIM_SCREEN_LINES = 6

/** Claude Code's own word for it: "shell still running", "2 shells". */
const LIVE_SHELLS_ON_SCREEN = /shells? still running|\b\d+\s+(?:background\s+)?shells?\b/i

export function screenShowsLiveShells(tail: string): boolean {
  return LIVE_SHELLS_ON_SCREEN.test(tail)
}

/** Why an automatic reclaim waits for another round, or null to go ahead.
 *
 *  The process tree decides whenever it could be read. When it could not, the
 *  pane is kept: an unreadable tree is not an empty one (reclaim_guard.py), and
 *  a reclaim also ends work that left the tree. The screen only names the
 *  reason better: a line like "shell still running" can stay on screen after
 *  the shell is done, so on its own it is not proof. */
export function liveWorkHold(
  probe: ReclaimProbe | null, screenTail: string,
): 'live-children' | 'screen-shells' | 'probe-unreadable' | null {
  if (probe?.probe_ok) return probe.work_count > 0 ? 'live-children' : null
  return screenShowsLiveShells(screenTail) ? 'screen-shells' : 'probe-unreadable'
}

/** Whether the timed sweep still waits after the window loaded.
 *
 *  A reload empties what the window knew about its panes in memory — which are
 *  mid-turn, what the user typed — and dates each reattached pane from its
 *  PTY's silence, so every quiet pane is old enough on the first round. The
 *  sweep restarts its clock at the load instead, as a fresh pane would. */
export function idleSweepHeldAfterLoad(loadedAt: number, thresholdMs: number, now: number): boolean {
  return now - loadedAt < thresholdMs
}

/** "123 node perf.js; 456 zsh -c …" for a diagnostics entry. */
export function describeProcesses(list: { pid: number; command: string }[] | undefined, total: number): string {
  const shown = (list ?? []).map((p) => `${p.pid} ${p.command}`).join('; ')
  const more = total > (list?.length ?? 0) ? ` (+${total - (list?.length ?? 0)} more)` : ''
  return shown ? shown + more : 'none'
}
