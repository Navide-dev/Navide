/**
 * sessionMarkerTurn.ts
 *
 * Vendors in the "marker camp" (every spec with `needsSessionMarker`) cannot
 * pin a session id at launch, so App.vue types Navide's own marker —
 * `<!-- agent-team-session: at-pane:<paneId> -->` — into a fresh pane as a
 * standalone prompt (sendSessionMarkerBootstrap). It is a REAL prompt, so the
 * CLI answers it with an ordinary assistant message, and every marker-camp
 * reader turns that answer into a normal `turn_complete` carrying text.
 *
 * That turn is Navide talking to itself: the user never started it. Its text
 * must not title the pane, must not chime "done", and must not be scanned for
 * inter-CLI MSG/SPAWN blocks.
 *
 * The gate is armed by the send itself (not by anything in the CLI log), so it
 * covers every marker-camp vendor identically — including cursor, whose reader
 * drops the marker's user row outright, and the vendors whose readers blank it
 * to "" via user_prompt_text(). It uses no time window: slow CLIs are free to
 * take minutes to answer.
 *
 * Kept out of App.vue because the handler is a closure inside an SFC the suite
 * cannot mount — same reason questionActionFor lives in cliAwaitingInput.ts.
 */

import { isInjectedMessageText } from './agentMessaging'
import { USER_RECORD_DETAILS } from './cliAwaitingInput'

/** What one `agent.activity` event means for an ARMED session-marker gate.
 *
 *  - 'suppress': this turn ended the marker's own turn — disarm and drop its
 *    user-visible side effects.
 *  - 'disarm': the user's own prompt arrived first (readers report a user
 *    record before that prompt's turn_complete), so the marker's turn is no
 *    longer the next one. Disarm without suppressing anything — this is what
 *    keeps a genuine first turn from ever being swallowed, e.g. when a CLI
 *    answers the marker with nothing a reader can see.
 *  - null: says nothing either way; leave the gate armed.
 *
 *  Callers must only consult this while the pane's gate is armed. */
export type MarkerTurnAction = 'suppress' | 'disarm' | null

export function markerTurnActionFor(ev: {
  event_type?: string
  detail?: string
  text?: string
}): MarkerTurnAction {
  if (ev.event_type === 'turn_complete') return 'suppress'
  if (ev.event_type !== 'agent_active') return null
  // A user record with real text is the person typing. The marker's own user
  // record never qualifies: user_prompt_text() blanks it (it opens with '<'),
  // and cursor's reader emits nothing for it at all. Injected envelopes are
  // Navide's too, so they disarm nothing either.
  if (ev.detail === undefined || !USER_RECORD_DETAILS.has(ev.detail)) return null
  if (!ev.text || isInjectedMessageText(ev.text)) return null
  return 'disarm'
}

/** Whether this event ends the marker's own turn. `replied`: a turn_complete of
 *  it was seen. The gate above closes there, but aider, antigravity, copilot and
 *  cursor may report another for the same turn, one per message, so the turn
 *  itself lasts until the next prompt: any user record after the reply, or one
 *  with the person's own text before it. */
export function markerTurnEnds(ev: { event_type?: string; detail?: string; text?: string }, replied: boolean): boolean {
  if (replied) return ev.event_type === 'agent_active' && USER_RECORD_DETAILS.has(ev.detail ?? '')
  return markerTurnActionFor(ev) === 'disarm'
}

/** Whether this turn end is no longer the marker's: Navide sent the pane something
 *  else at `sentAt`, and the turn did not end before that. Not left to the reader
 *  alone, as a CLI may say nothing to the marker, or its log leave out a prompt. */
export function markerTurnOver(ev: { event_type?: string; timestamp?: string }, sentAt: number | undefined): boolean {
  return sentAt !== undefined && ev.event_type === 'turn_complete' && !(Date.parse(ev.timestamp ?? '') < sentAt)
}

/** Startup screens that swallow keystrokes until the user answers them.
 *
 *  Codex 0.154 stops at "Hooks need review" (enter/esc only) whenever a pane
 *  home carries hooks the user has not trusted under that path. Pasting the
 *  session marker into that screen loses it: the rollout never carries the
 *  marker, cwd matching refuses to guess between sibling panes, and the pane
 *  ends up with no resume id. These are NOT the trust prompts
 *  `dismissStartupDialog` answers with Enter — answering a hook-trust question
 *  on the user's behalf is not ours to do; the bootstrap waits instead. */
export const STARTUP_BLOCKING_DIALOG_PATTERNS: RegExp[] = [
  /Hooks need review/i,
  /Press enter to confirm or esc to go back/i
]

/** True while the rendered screen tail shows a keystroke-swallowing dialog.
 *  Whitespace is collapsed so a prompt wrapped across lines still matches. */
export function screenShowsBlockingDialog(screen: string): boolean {
  const text = screen.replace(/\s+/g, ' ')
  return STARTUP_BLOCKING_DIALOG_PATTERNS.some((re) => re.test(text))
}

/** Codex asking the user to approve a hook it has not seen before.
 *
 *  Deliberately narrower than the list above: the other pattern there is any
 *  confirm prompt, while this one identifies the hook Navide itself injected
 *  as the thing standing in front of the pane. Acting on the broader match
 *  would switch the hook off because the user happened to be answering
 *  something else. */
const HOOK_TRUST_PROMPT = /Hooks need review/i

export function screenShowsHookTrustPrompt(screen: string): boolean {
  return HOOK_TRUST_PROMPT.test(screen.replace(/\s+/g, ' '))
}

/** A restore placeholder names the old conversation, not the current launch. */
export function hasDetectedCodexSession(pane: {
  agentKey: string
  pinnedSessionId?: string
  pinnedFromRestore?: boolean
}): boolean {
  return pane.agentKey === 'codex' && !!pane.pinnedSessionId && !pane.pinnedFromRestore
}
