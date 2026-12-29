/**
 * Pane rescue (plan plan_c798c5): find the panes that stopped, say why, and
 * pick what Navide does about it. G4's per-pane check (paneRecoveryCheck.ts)
 * decides the switch-related problems; this adds the ones that happen at any
 * time — an update menu, a trust prompt, a CLI that hangs mid-turn — and the
 * calls a rescue has to make on top: what only the user can decide, what is
 * worth waiting out, and which finished panes are better closed than revived.
 * 12-09: ~30 panes across five commanders were brought back by hand.
 *
 * Kept free of App.vue state so the suite can drive it.
 */

import { fenceExternalContent } from './agentMessaging'
import { matchAwaitingInput } from './cliAwaitingInput'
import { BARE_LIMIT_RE } from './cliUsageLimit'
import { liveWorkHold, type ReclaimProbe } from './idleReclaim'
import { PANE_STUCK_AFTER_MS } from './paneStuck'
import { paneProblems, remediesFor, type PaneCheckInput, type PaneProblem, type PaneRemedy } from './paneRecoveryCheck'
import { EXHAUSTED_USED_PCT, windowRemaining } from './quotaFailover'
import { readingIsCurrent, type UsageSnapshot } from '../composables/useUsage'

export type RescueProblem = PaneProblem | 'update-prompt' | 'trust-folder' | 'hung-busy' | 'quota' | 'resume-menu' | 'open-elsewhere' | SessionWait

/** What messages wait for: the user's pick, or the pane to change over to it. */
export type SessionWait = 'session-choice' | 'session-not-switched'

export type RescueRemedy = PaneRemedy | 'skip-update' | 'accept-trust'

export interface RescueInput extends PaneCheckInput {
  /** False for a restore placeholder: no CLI behind it on purpose. */
  realized: boolean
  /** lib/updatePrompt's reading of the visible screen. */
  updatePrompt: 'none' | 'known' | 'suspect'
  /** A folder-trust prompt: for the pane's own workspace, or another folder. */
  trustPrompt: 'none' | 'own-folder' | 'other-folder'
  /** Out of quota and waiting for the reset (not a stale menu). */
  quotaOut: boolean
  /** Claude Code's resume-from-summary menu is up and waits for an answer
   *  (screenShowsResumeMenu). Only the user picks an option. */
  resumeMenu?: boolean
  /** A newer conversation went on without the pane, and the pane is not on the user's pick. */
  sessionWait?: SessionWait
  /** lib/paneStuck: when a turn in flight went quiet, else null. */
  hungSince: number | null
  /** Its CLI was started, printed nothing, and repaints did not help. */
  silentStart?: boolean
  /** Work still runs under the pane — a command, a build, a dev server the
   *  user started after the CLI ended — or its process tree could not be read
   *  (lib/idleReclaim liveWorkHold). Navide does not restart over it. */
  liveWork: boolean
  /** Another pane runs the same conversation: Navide and agents do not reopen it. */
  openElsewhere?: boolean
  /** The user asks (the health panel, a chat's button): theirs to run it in two panes. */
  byUser?: boolean
  /** Its last turn reported the work finished and nothing waits on it. */
  taskDone: boolean
  /** How long the head of its message queue has waited, counted from no
   *  earlier than the window's last stall; null when nothing is queued. */
  queuedWaitMs: number | null
  /** How long its PTY has printed nothing, by the backend's clock (the
   *  window's stops while it is not taking output); null when unknown. */
  ptyQuietMs: number | null
}

/** A queue whose head has waited this long, with the pane not mid-turn, is
 *  stuck. Shorter, it is still moving or the window was the one stalled
 *  (12-10 16:52: Navide指揮 was reported stopped while it was working). */
export const QUEUE_STUCK_AFTER_MS = 3 * 60_000

export interface RescueDiagnosis {
  problems: RescueProblem[]
  /** What Navide may do on its own, in order. */
  remedies: RescueRemedy[]
  /** Problems only the user can settle. */
  needsUser: RescueProblem[]
  /** Problems that clear on their own. */
  waiting: RescueProblem[]
  /** Finished work: closing beats reviving. Only ever a suggestion. */
  suggestClose: boolean
  /** A restart was held back because work still runs under the pane. */
  held: boolean
  /** Told even with the automatic rescue switched off: nothing else says it. */
  tellAlways?: boolean
}

const WAITING: ReadonlySet<RescueProblem> = new Set(['still-starting', 'quota'])

export function diagnosePane(input: RescueInput): RescueDiagnosis {
  const none: RescueDiagnosis = { problems: [], remedies: [], needsUser: [], waiting: [], suggestClose: false, held: false }
  if (!input.realized) return none
  const base = paneProblems(input)
  // Not coming up on its own any more. Told, never restarted: what the CLI is
  // doing is unknown, and rebuilding it is the user's call.
  if (input.silentStart && base.includes('still-starting')) {
    // Which conversation it goes on with comes first: messages wait for that answer.
    if (input.sessionWait === 'session-choice' && input.queued > 0) {
      return { ...none, problems: ['session-choice'], needsUser: ['session-choice'], tellAlways: true }
    }
    return { ...none, problems: ['hung-busy'], needsUser: ['hung-busy'], tellAlways: true }
  }
  const problems: RescueProblem[] = [...base]
  let remedies: RescueRemedy[] = remediesFor(base)
  const settling: RescueProblem[] = []
  if (base.includes('queue-stuck')) {
    const stuck = input.queuedWaitMs !== null && input.queuedWaitMs >= QUEUE_STUCK_AFTER_MS && input.status !== 'running'
    if (!stuck) {
      remedies = remedies.filter((r) => r !== 'pump')
      settling.push('queue-stuck')
    }
  }
  const needsUser: RescueProblem[] = base.filter((p) => !WAITING.has(p) && remediesFor([p]).length === 0)
  const alive = !base.includes('exited') && !base.includes('still-starting')
  if (alive) {
    if (input.updatePrompt !== 'none') {
      problems.push('update-prompt')
      if (input.updatePrompt === 'known') remedies.push('skip-update')
      else needsUser.push('update-prompt')
    }
    // A pane on the dialog reads idle or awaiting; one that is running is working, and
    // the words on its screen are its output.
    if (input.trustPrompt !== 'none' && input.status !== 'running') {
      problems.push('trust-folder')
      if (input.trustPrompt === 'own-folder') remedies.push('accept-trust')
      else needsUser.push('trust-folder')
    }
    if (input.quotaOut && !input.staleLimitMenu) problems.push('quota')
    if (input.resumeMenu) {
      problems.push('resume-menu')
      needsUser.push('resume-menu')
    }
    // Only once something waits for the answer: until then its badge says it.
    // A busy pane changes over by itself when its turn ends, as the user was told.
    const taking = input.sessionWait === 'session-not-switched' && input.status === 'running'
    if (input.sessionWait && input.queued > 0 && !taking) {
      problems.push(input.sessionWait)
      needsUser.push(input.sessionWait)
    }
    // A turn quiet this long may be a long command that prints nothing (a
    // queued test run, a build, a release script): only an empty process
    // tree makes it a hang.
    if (input.hungSince !== null) {
      problems.push('hung-busy')
      // Only the backend can say the CLI really went quiet: a window that is
      // not taking output sees every pane go quiet. Unknown is not quiet.
      const ptyQuiet = input.ptyQuietMs !== null && input.ptyQuietMs >= PANE_STUCK_AFTER_MS
      if (!ptyQuiet) settling.push('hung-busy')
      else if (!input.liveWork && !remedies.includes('reopen')) remedies.push('reopen')
    }
  }
  const waiting = [...problems.filter((p) => WAITING.has(p)), ...settling]
  const held = input.liveWork && (problems.includes('exited') || problems.includes('hung-busy'))
  if (held) {
    remedies = remedies.filter((r) => r !== 'reopen')
    if (problems.includes('hung-busy') && !waiting.includes('hung-busy')) waiting.push('hung-busy')
  }
  if (base.includes('exited') && input.taskDone && input.queued === 0 && !input.liveWork) {
    return { problems, remedies: [], needsUser: [], waiting, suggestClose: true, held: false }
  }
  if (input.openElsewhere && remedies.includes('reopen')) {
    problems.push('open-elsewhere')
    if (!input.byUser) {
      remedies = remedies.filter((r) => r !== 'reopen')
      needsUser.push('open-elsewhere')
    }
  }
  return { problems, remedies, needsUser, waiting, suggestClose: false, held }
}

/** The problems the window has words for. */
export function namedProblems(problems: readonly RescueProblem[]): RescueProblem[] {
  return problems.filter((p) => p !== 'open-elsewhere')
}

/** A message that was meant for a stopped pane and did not go in. */
export interface MissedMessage {
  key: string
  from: string
  text: string
  at: number
  status: 'failed' | 'queued'
  /** From outside the user's own panes (a chat, a remote device, an MCP
   *  client): handed over inside the external-content boundary. */
  external?: boolean
}

export interface MissedItem extends MissedMessage {
  /** Copies of the same message from the same sender, this one included. */
  count: number
  /** Old enough that what it asked may no longer hold. */
  stale: boolean
}

/** Older than this, a missed message is marked as possibly out of date. */
export const MISSED_STALE_MS = 2 * 60 * 60_000

const normalize = (text: string): string => text.replace(/\s+/g, ' ').trim()

/** The missed messages, each once (the latest copy kept), oldest first. Old
 *  ones are marked, never dropped: the pane decides what still applies. */
export function missedMessageList(messages: readonly MissedMessage[], now: number): MissedItem[] {
  const byKey = new Map<string, MissedItem>()
  for (const msg of [...messages].sort((a, b) => a.at - b.at)) {
    const id = `${msg.from}\u0000${normalize(msg.text)}`
    const count = (byKey.get(id)?.count ?? 0) + 1
    byKey.set(id, { ...msg, count, stale: now - msg.at > MISSED_STALE_MS })
  }
  return [...byKey.values()].sort((a, b) => a.at - b.at)
}

/** Automatic rescues of one pane within RESCUE_WINDOW_MS before Navide stops
 *  trying and tells the user instead. */
export const RESCUE_MAX_ATTEMPTS = 2
export const RESCUE_WINDOW_MS = 30 * 60_000

/** A watch round this late after the last one, or a backend round trip this
 *  slow, means the window itself was stalled: what it saw of its panes then
 *  (queues not moving, no output) is the window's doing, not theirs. */
export const RESCUE_STALL_GAP_MS = 60_000
export const RESCUE_SLOW_PING_MS = 5_000

/** `pingMs` null: the round trip failed or timed out. */
export function windowStalled(sinceLastRoundMs: number, pingMs: number | null): boolean {
  return sinceLastRoundMs >= RESCUE_STALL_GAP_MS || pingMs === null || pingMs >= RESCUE_SLOW_PING_MS
}

/** The same finding on the same pane is not told again for this long, even
 *  across a reclaim and a wake (12-17: each wake landed on the resume menu
 *  again under a new pane id and was told again). A different finding is told
 *  at once. */
export const RESCUE_RETELL_MS = 30 * 60_000

/** Whether to tell `finding` for the pane known as `identity` (one that
 *  outlives its pane id: workspace and name), recording it when so. */
export function rescueTellDue(told: Map<string, { finding: string; at: number }>, identity: string,
  finding: string, now: number): boolean {
  for (const [id, entry] of told) if (now - entry.at >= RESCUE_RETELL_MS) told.delete(id)
  const last = told.get(identity)
  if (last && last.finding === finding) return false
  told.set(identity, { finding, at: now })
  return true
}

/** A pump that did not move a stuck queue in this long is told to the user. */
export const RESCUE_PUMP_GIVE_UP_MS = 5 * 60_000

/** `attempts` are the times this pane was rescued automatically. */
export function rescueAllowed(attempts: readonly number[], now: number): boolean {
  return attempts.filter((at) => now - at < RESCUE_WINDOW_MS).length < RESCUE_MAX_ATTEMPTS
}

/** Claude Code's exit banner is the last thing on screen: the CLI is gone
 *  though the pane's badge may still read waiting or running. 12-09 09:35:
 *  發版準備-0255-續 exited after a message and read busy for 50 minutes. */
export function screenShowsCliExited(tail: string): boolean {
  const text = tail.replace(/\s+/g, ' ')
  const at = text.lastIndexOf('Resume this session with')
  if (at < 0) return false
  // The banner, its session id, Navide's own exit line, at most a shell prompt.
  return /^Resume this session with:? claude (?:--resume|-r) \S+(?: \[session\][^[]*?)*(?: [^\[]{0,60}[$%#❯>])? ?$/.test(text.slice(at))
}

/** One of Claude Code's resume dialogs is the live dialog on screen, not
 *  text quoted above the input box or typed into it: the resume-from-summary
 *  menu (2.1.339: "Resume from summary (instant, recommended)" / "Resume full
 *  session as-is") or "Resume this conversation?" (Resume / Start a new
 *  conversation). 12-12 qa-bloomtap: a pane parked on one was reported healthy. */
export function screenShowsResumeMenu(screen: string): boolean {
  return /\d\. Resume from summary\b.{0,300}?\d\. Resume full session as-is|Resume this conversation\?.{0,600}?\d\. Start a new conversation/.test(screen.replace(/\s+/g, ' ')) && matchAwaitingInput('claude', screen)
}

/** Non-empty bottom lines read for a limit notice: it stands just above the
 *  input box, or heads the limit menu. */
const QUOTA_STOP_LINES = 16
/** Windows a CLI stops on: the account's and one model's. A spare pool at zero
 *  (on-demand, credits) stops nothing by itself. */
const QUOTA_STOP_KINDS = /^(?:session|weekly|monthly)$|-model$/

/** An idle pane stopped on its limit notice: the words near the bottom of the
 *  screen AND its account's current reading with a window at the line, one
 *  model's included (the pane's quota flag speaks for the whole account only).
 *  Either alone is not enough: the words can be quoted. */
export function quotaStopOnScreen(screen: string, reading: UsageSnapshot | undefined, now: number): boolean {
  const bottom = screen.split('\n').filter((line) => line.trim() !== '').slice(-QUOTA_STOP_LINES).join(' ').replace(/\s+/g, ' ')
  if (!BARE_LIMIT_RE.test(bottom) || !readingIsCurrent(reading)) return false
  return reading!.windows.some((w) => {
    if (!QUOTA_STOP_KINDS.test(w.kind) || w.expired || (w.resetsAt && Date.parse(w.resetsAt) <= now)) return false
    const left = windowRemaining(w)
    return left !== null && left <= 100 - EXHAUSTED_USED_PCT
  })
}

/** The last turn on screen ended in a report back (the bare-line protocol's
 *  closing line), so the work it was given is handed in. */
export function screenSaysWorkDone(tail: string): boolean {
  const end = tail.lastIndexOf('---MSG-END---')
  return end >= 0 && !/\S/.test(tail.slice(end + '---MSG-END---'.length).replace(/Resume this session with:[^\n]*|\[session\][^\n]*|[─━│╭╮╰╯>❯?\s]/g, ''))
}

/** The user ended the CLI themselves: `/exit` or `/quit` at its prompt, or the
 *  second Ctrl-C / Ctrl-D it asks for. Such a pane is listed, never revived on
 *  its own. The prompt glyphs are the ones submitTurnConfirm reads a composer
 *  by: `>` and `❯` (Claude Code, Copilot, Droid), `›` (Codex), and a framed
 *  box's `│ >` (Gemini). Claude writes "Ctrl-C ... to exit", Codex "Ctrl+C
 *  ... to quit", Gemini "Ctrl+C ... to exit". */
const USER_EXIT_RE = /(?:^|\n)[\s│]*[>❯›]\s*\/(?:exit|quit)\b|Press Ctrl[-+][CD] again to (?:exit|quit)/i

export function screenShowsUserExit(tail: string): boolean {
  return USER_EXIT_RE.test(tail)
}

type Translate = (key: string, params?: Record<string, unknown>) => string

/** The one message a rescued pane gets: carry on (when it was resumed), then
 *  what it missed, oldest first. Old ones are marked and nothing in it is to
 *  be acted on blindly; a message no pane of the user sent stays inside the
 *  external-content boundary, as it was on first delivery. */
export function missedMessagesHandoff(
  items: readonly MissedItem[], resumed: boolean, t: Translate, when: (at: number) => string,
): string {
  const lines = items.map((m, i) => {
    const flags = [m.stale ? t('rescue.handoff.stale') : '', m.count > 1 ? t('rescue.handoff.repeated', { count: m.count }) : ''].filter(Boolean).join(' ')
    return `${i + 1}. [${when(m.at)}] ${m.from}${flags ? ` ${flags}` : ''}\n${m.external ? fenceExternalContent(m.text) : m.text}`
  })
  const head = resumed ? [t('rescue.handoff.resumed')] : []
  if (items.length) head.push(t('rescue.handoff.intro', { count: items.length }))
  return [head.join('\n'), ...lines].join('\n\n')
}

/** Whether a restart would cut work off: anything running under the pane by
 *  its process tree (a queued test run, a build, a release script, a Monitor,
 *  a dev server started after the CLI ended), and a tree that could not be read
 *  at all — the same rule as the idle reclaim (liveWorkHold). */
export function workUnderPane(probe: ReclaimProbe | null, screenTail: string): boolean {
  return liveWorkHold(probe, screenTail) !== null
}

/** How long a pane's process-tree reading is reused before it is read again. */
export const RESCUE_PROBE_EVERY_MS = 3 * 60_000

/** Whether a kept process-tree reading still answers for a pane. Only while
 *  the pane is in the state it was read in: work found under a running CLI
 *  says nothing once that CLI has ended, and kept it held — listed as
 *  recovering on its own — next to an ended pane offered Bring back. */
export function reuseRescueProbe(cached: { at: number; ended: boolean } | undefined, ended: boolean, now: number): boolean {
  return !!cached && cached.ended === ended && now - cached.at < RESCUE_PROBE_EVERY_MS
}

const FAILURE_KEYS: Readonly<Record<string, string>> = {
  'not-resumable': 'no-conversation',
  'no-session': 'no-conversation',
  'session-mismatch': 'no-conversation',
  'live-work': 'live-work',
  locked: 'in-progress',
  'in-progress': 'in-progress',
  busy: 'busy',
  'spawn-failed': 'not-started',
  'realize-failed': 'not-started',
  'probe-failed': 'not-started',
  'missing-pane': 'pane-gone',
  'unknown-pane-id': 'pane-gone',
  'pane-not-open': 'pane-gone',
}

/** The i18n key that tells the user why a pane did not come back. */
export function rescueFailureKey(reason: string | undefined): string {
  return `rescue.fail.${(reason && FAILURE_KEYS[reason]) || 'generic'}`
}
