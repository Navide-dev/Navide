// Permission prompts of opencode and kilo, read off fixtures.
//
// kilo-permission.txt is a real screen: kilo 7.4.22 run in a Navide terminal
// pane with its permissions set to ask, its PTY bytes replayed through a
// terminal emulator (2026-12-13). opencode-permission.from-source.txt is
// assembled from opencode 1.15.12's own source, not run on a machine; kilo, an
// opencode fork, draws the same prompt. kilo-always-allow-confirm.txt is the
// real confirmation kilo 7.4.22 asks next once "Allow always" is picked
// (2026-12-14, the same way, cut to the left of its sidebar).
// kilo-permission-narrow.txt is the same prompt in a 44-column pane, where
// the hint beside the choices is cut to "enter conf".
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { matchAwaitingInput } from '../cliAwaitingInput'
import { idleReclaimThresholdMs, reclaimBlockedBy, type ReclaimCandidate } from '../idleReclaim'
import { resolveAnswerKeys, type PaneAnswer } from '../paneAnswerKeys'

const ESC = '\x1b'
function fixture(name: string): string {
  return readFileSync(join(__dirname, 'fixtures', 'cli-prompts', name), 'utf8')
}

// "Allow once" highlighted, as a new prompt starts (see paneAnswerKeys.choiceRow.test.ts).
function resolve(agentKey: string, answer: PaneAnswer, screen: string, awaitingKind: string | null = answer.kind) {
  return resolveAnswerKeys({ agentKey, displayStatus: 'awaiting', awaitingKind, screen, answer, selectedChoice: 0 })
}

const NOW = 1_700_000_000_000

/** A pane quiet for 31 minutes whose badge follows the screen watcher. */
function quietPane(agentKey: string, screen: string): ReclaimCandidate {
  return {
    realized: true, restoring: false, focused: false, resumeSessionId: 'sess-1',
    rebuilding: false, loopActive: false, preparationStatus: 'ready', injectionStatus: 'done',
    spawnReportPending: false, hasRef: true,
    displayStatus: matchAwaitingInput(agentKey, screen) ? 'awaiting' : 'idle',
    hasDraft: false, lastTouchedAt: NOW - 31 * 60_000, managerRouting: false,
    globalManagerRouting: false, stageWatched: false, hasQueuedMessages: false,
    turnInFlight: false,
  }
}

const CASES: { agent: string; prompt: string; idle: string }[] = [
  {
    agent: 'opencode',
    prompt: 'opencode-permission.from-source.txt',
    idle: '  ┃  Build · Model\n  ╹▀▀▀▀▀▀▀▀\n                tab agents  ctrl+p commands',
  },
  {
    agent: 'kilo',
    prompt: 'kilo-permission.txt',
    idle: '  ┃  Code · Auto Free Kilo Gateway\n  ╹▀▀▀▀▀▀▀▀\n   ■■■⬝⬝⬝⬝⬝  esc interrupt        tab agents  ctrl+p commands',
  },
]

describe.each(CASES)('$agent: a permission prompt on screen', ({ agent, prompt, idle }) => {
  it('reads as awaiting', () => {
    expect(matchAwaitingInput(agent, fixture(prompt))).toBe(true)
  })

  it('does not read the idle or busy screen as awaiting', () => {
    expect(matchAwaitingInput(agent, idle)).toBe(false)
  })

  it('keeps the pane from the 30-minute idle sweep', () => {
    const t = idleReclaimThresholdMs('30')
    expect(reclaimBlockedBy(quietPane(agent, fixture(prompt)), t, NOW)).toBe('not-idle')
    expect(reclaimBlockedBy(quietPane(agent, idle), t, NOW)).toBeNull()
  })
})

describe.each(['opencode', 'kilo'])('%s', (agent) => {
  const screen = fixture(agent === 'kilo' ? 'kilo-permission.txt' : 'opencode-permission.from-source.txt')

  it('allow is Enter on the highlighted "Allow once"; deny is Esc, the prompt\'s own Reject', () => {
    expect(resolve(agent, { kind: 'permission', choice: 'allow' }, screen)).toEqual({ ok: true, keys: '\r', steps: ['\r'], selected: [0] })
    expect(resolve(agent, { kind: 'permission', choice: 'deny' }, screen)).toEqual({ ok: true, keys: ESC })
  })

  it('refuses without the prompt on screen, and for a question answer', () => {
    expect(resolve(agent, { kind: 'permission', choice: 'allow' }, CASES[0].idle).ok).toBe(false)
    expect(resolve(agent, { kind: 'question', option: 1 }, screen).ok).toBe(false)
  })
})
// A pane read as awaiting gets no messages and is never reclaimed, so a prompt
// pattern must hold only while the prompt itself is on screen: an agent reply
// that quotes the prompt's words, or what is left once it was answered, must
// not match.
describe.each(['opencode', 'kilo'])('%s', (agent) => {
  it('does not read a reply naming the three choices as awaiting', () => {
    expect(matchAwaitingInput(agent, '  ┃  The prompt shows Allow once   Allow always   Reject; pick Allow once.')).toBe(false)
  })

  it('does not read an answered prompt as awaiting', () => {
    expect(matchAwaitingInput(agent, '  ┃  $ touch navide-probe.txt\n     ▣  Build · Model\n                tab agents  ctrl+p commands')).toBe(false)
  })
})


// Picking "Allow always" asks once more ("△ Always allow … Confirm  Cancel"):
// the pane still waits. Esc there goes back to the three choices rather than
// refusing, so no answer is pressed on it from here.
describe('kilo: the "Always allow" confirmation', () => {
  const confirm = fixture('kilo-always-allow-confirm.txt')

  it('reads as awaiting, and keeps the pane from the idle sweep', () => {
    expect(matchAwaitingInput('kilo', confirm)).toBe(true)
    expect(reclaimBlockedBy(quietPane('kilo', confirm), idleReclaimThresholdMs('30'), NOW)).toBe('not-idle')
  })

  it('is answered with no keys', () => {
    expect(resolve('kilo', { kind: 'permission', choice: 'allow' }, confirm).ok).toBe(false)
    expect(resolve('kilo', { kind: 'permission', choice: 'deny' }, confirm).ok).toBe(false)
  })

  it('does not read a reply naming its two choices as awaiting', () => {
    expect(matchAwaitingInput('kilo', '  ┃  △ Always allow asks again: Confirm   Cancel, and enter confirm takes it.')).toBe(false)
  })
})

// A narrow pane cuts the hint under the choices ("enter conf"): the bordered
// row of the three choices is what marks the prompt.
describe('kilo: a permission prompt in a narrow pane', () => {
  const narrow = fixture('kilo-permission-narrow.txt')

  it('reads as awaiting, and allow / deny are answered as on a wide pane', () => {
    expect(matchAwaitingInput('kilo', narrow)).toBe(true)
    expect(resolve('kilo', { kind: 'permission', choice: 'allow' }, narrow)).toEqual({ ok: true, keys: '\r', steps: ['\r'], selected: [0] })
    expect(resolve('kilo', { kind: 'permission', choice: 'deny' }, narrow)).toEqual({ ok: true, keys: ESC })
  })

  it('does not read a reply listing the three choices on a line of its own as awaiting', () => {
    expect(matchAwaitingInput('kilo', '  ┃  The choices are:\n  ┃  Allow once, Allow always, Reject\n  ┃')).toBe(false)
    expect(matchAwaitingInput('kilo', '     Allow once   Allow always   Reject\n     were the three choices.')).toBe(false)
  })
})
