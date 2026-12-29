import { describe, it, expect } from 'vitest'
import {
  hasDetectedCodexSession,
  markerTurnActionFor,
  markerTurnOver,
  screenShowsBlockingDialog,
  screenShowsHookTrustPrompt
} from '../sessionMarkerTurn'

type Activity = { event_type?: string; detail?: string; text?: string }

/** The state machine App.vue runs over the gate, so the sequences below are
 *  tested the way they actually behave rather than one event at a time. */
function runGate(events: Activity[]): { suppressed: boolean[]; armedAtEnd: boolean } {
  let armed = true
  const suppressed: boolean[] = []
  for (const ev of events) {
    let isMarkerReply = false
    if (armed) {
      const action = markerTurnActionFor(ev)
      if (action) armed = false
      isMarkerReply = action === 'suppress'
    }
    if (ev.event_type === 'turn_complete') suppressed.push(isMarkerReply)
  }
  return { suppressed, armedAtEnd: armed }
}

describe('markerTurnActionFor', () => {
  it('suppresses the turn that ends the marker prompt', () => {
    expect(markerTurnActionFor({ event_type: 'turn_complete', text: 'Understood!' })).toBe('suppress')
  })

  it('disarms on a real user prompt, whichever spelling the reader uses', () => {
    for (const detail of ['user', 'prompt', 'user_message']) {
      expect(markerTurnActionFor({ event_type: 'agent_active', detail, text: 'fix the resize bug' })).toBe('disarm')
    }
  })

  it('is not disarmed by the marker record itself', () => {
    // Every reader that reports the marker's user record blanks its text via
    // user_prompt_text() (it opens with '<'); cursor emits nothing at all.
    expect(markerTurnActionFor({ event_type: 'agent_active', detail: 'user', text: '' })).toBe(null)
    expect(markerTurnActionFor({ event_type: 'agent_active', detail: 'user_message' })).toBe(null)
  })

  it('is not disarmed by an injected inter-CLI envelope', () => {
    expect(
      markerTurnActionFor({ event_type: 'agent_active', detail: 'user', text: '[Navide MSG] from: alice\nhi' })
    ).toBe(null)
  })

  it('ignores tool activity and unknown event types', () => {
    expect(markerTurnActionFor({ event_type: 'agent_active', detail: 'Bash', text: 'ls' })).toBe(null)
    expect(markerTurnActionFor({ event_type: 'agent_active' })).toBe(null)
    expect(markerTurnActionFor({ event_type: 'session_start' })).toBe(null)
  })
})

describe('session-marker gate sequences', () => {
  it('suppresses the marker reply and leaves the first real turn alone', () => {
    // cursor-shaped: the marker's user row is dropped by the reader, so the
    // reply's turn_complete is the first event the gate sees.
    const { suppressed, armedAtEnd } = runGate([
      { event_type: 'turn_complete', detail: 'assistant', text: 'Noted — how can I help?' },
      { event_type: 'agent_active', detail: 'user', text: 'refactor the watcher' },
      { event_type: 'turn_complete', detail: 'assistant', text: 'Done. ---MSG-START---' },
    ])
    expect(suppressed).toEqual([true, false])
    expect(armedAtEnd).toBe(false)
  })

  it('suppresses the marker reply when the reader also reports the marker record', () => {
    // codex/copilot/qwen-shaped: a user record arrives first, blanked to ''.
    const { suppressed } = runGate([
      { event_type: 'agent_active', detail: 'user_message', text: '' },
      { event_type: 'agent_active', detail: 'Read', text: '' },
      { event_type: 'turn_complete', detail: 'assistant', text: 'Acknowledged.' },
      { event_type: 'agent_active', detail: 'user_message', text: 'ship the release' },
      { event_type: 'turn_complete', detail: 'assistant', text: 'Shipped.' },
    ])
    expect(suppressed).toEqual([true, false])
  })

  it('never swallows a real turn when the CLI answers the marker invisibly', () => {
    // No turn_complete ever arrives for the marker. The user's own prompt
    // disarms the gate, so their turn keeps every side effect.
    const { suppressed, armedAtEnd } = runGate([
      { event_type: 'agent_active', detail: 'user', text: 'write the migration' },
      { event_type: 'turn_complete', detail: 'assistant', text: 'Migration written.' },
    ])
    expect(suppressed).toEqual([false])
    expect(armedAtEnd).toBe(false)
  })

  it('suppresses at most one turn', () => {
    const { suppressed } = runGate([
      { event_type: 'turn_complete', detail: 'assistant', text: 'Noted.' },
      { event_type: 'turn_complete', detail: 'assistant', text: 'Anything else?' },
    ])
    expect(suppressed).toEqual([true, false])
  })
})

describe('Codex identity arriving during startup', () => {
  it('keeps bootstrap for a saved conversation placeholder until a real ID arrives', () => {
    const pane = { agentKey: 'codex', pinnedSessionId: 'saved-id', pinnedFromRestore: true }
    expect(hasDetectedCodexSession(pane)).toBe(false)
    pane.pinnedSessionId = 'current-cli-id'
    pane.pinnedFromRestore = false
    expect(hasDetectedCodexSession(pane)).toBe(true)
  })

  it('keeps the existing fallback when hooks are absent or untrusted', () => {
    expect(hasDetectedCodexSession({ agentKey: 'codex' })).toBe(false)
    expect(hasDetectedCodexSession({ agentKey: 'codex', pinnedSessionId: '' })).toBe(false)
  })

  it('does not change another vendor bootstrap policy', () => {
    expect(hasDetectedCodexSession({ agentKey: 'qwen', pinnedSessionId: 'known-id' })).toBe(false)
  })
})

describe('screenShowsBlockingDialog', () => {
  // Rendered by Codex 0.154 in a pane whose home mirrors untrusted hooks; the
  // marker pasted into this screen was lost and the pane never got a resume
  // id (2026-09-16, pane ccd2efbf). Lines as xterm renders them.
  const hooksReview = [
    'Hooks need review',
    '8 hooks are new or changed.',
    'Hooks can run outside the sandbox after you trust them.',
    '',
    '› 1. Review hooks',
    '  2. Trust all and continue',
    "  3. Continue without trusting (hooks won't run)",
    '',
    'Press enter to confirm or esc to go back'
  ].join('\n')

  it('holds on the Codex hook-trust screen', () => {
    expect(screenShowsBlockingDialog(hooksReview)).toBe(true)
  })

  it('still matches when a narrow pane wraps the confirm line', () => {
    const wrapped = hooksReview.replace(
      'Press enter to confirm or esc to go back',
      'Press enter to confirm or\n  esc to go back'
    )
    expect(screenShowsBlockingDialog(wrapped)).toBe(true)
  })

  it('lets the ordinary ready prompt through', () => {
    const ready = [
      '>_ OpenAI Codex (v0.154.0)',
      'model:       loading   /model to change',
      'directory:   ~/Desktop/Agent-Team',
      'permissions: YOLO mode',
      '',
      '› Ask Codex to do anything',
      '? for shortcuts'
    ].join('\n')
    expect(screenShowsBlockingDialog(ready)).toBe(false)
  })

  it('is not the workspace-trust prompt dismissStartupDialog answers itself', () => {
    // "Press enter to continue" is auto-accepted elsewhere; this gate must
    // not start holding on it, or trusted-workspace spawns would stall.
    expect(screenShowsBlockingDialog('Do you trust the contents of this folder?\nPress enter to continue')).toBe(false)
    expect(screenShowsBlockingDialog('')).toBe(false)
  })
})

describe('screenShowsHookTrustPrompt', () => {
  // Acting on this switches the injected Codex hook off for every later pane,
  // so it has to identify OUR hook as the thing blocking the pane — not any
  // confirm prompt that happens to be on screen.
  it('matches the hook approval screen, wrapped or not', () => {
    expect(screenShowsHookTrustPrompt('Hooks need review')).toBe(true)
    expect(screenShowsHookTrustPrompt('  hooks   need\n  review before they can run.  ')).toBe(true)
    expect(
      screenShowsHookTrustPrompt('1. Review hooks\n2. Trust all and continue\nHooks need review')
    ).toBe(true)
  })

  it('does not match the other blocking dialogs', () => {
    // screenShowsBlockingDialog is deliberately broader. If this narrower one
    // matched the same things, answering an unrelated confirm prompt would
    // disable the hook.
    const confirm = 'Press enter to confirm or esc to go back'
    expect(screenShowsBlockingDialog(confirm)).toBe(true)
    expect(screenShowsHookTrustPrompt(confirm)).toBe(false)

    expect(screenShowsHookTrustPrompt('Do you trust the contents of this folder?')).toBe(false)
    expect(screenShowsHookTrustPrompt('> Ask Codex to do anything')).toBe(false)
    expect(screenShowsHookTrustPrompt('')).toBe(false)
  })
})

describe('markerTurnOver: Navide has sent something else since', () => {
  const SENT = Date.parse('2026-12-26T10:00:05.400Z')
  const end = (timestamp?: string) => ({ event_type: 'turn_complete', timestamp, text: 'Shall I push it?' })

  it('the next turn to end is that one, reply to the marker or not', () => {
    expect(markerTurnOver(end('2026-12-26T10:00:09Z'), SENT)).toBe(true)
    expect(markerTurnOver(end(''), SENT)).toBe(true) // a Stop hook carries no time
    expect(markerTurnOver(end(), SENT)).toBe(true)
  })

  it('but one that ended before it was sent is still the marker’s', () => {
    expect(markerTurnOver(end('2026-12-26T10:00:05Z'), SENT)).toBe(false)
  })

  it('nothing else ends it, nor any turn while nothing was sent', () => {
    expect(markerTurnOver({ event_type: 'agent_active' }, SENT)).toBe(false)
    expect(markerTurnOver(end('2026-12-26T10:00:09Z'), undefined)).toBe(false)
  })
})
