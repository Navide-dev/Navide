// opencode/kilo's three choices look the same whichever is selected: only the
// highlight tells (platform/terminal/lib/selectedChoice). The keys are worked
// out from the highlighted one, and each step goes in only while the highlight
// is where the steps before it should have put it. Arrows wrap round the row
// (kilo 7.4.22, measured on a real PTY), so the shorter way is taken.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { resolveAnswerKeys, writeAnswerSteps, type PaneAnswer } from '../paneAnswerKeys'

const RIGHT = '\x1b[C'
const LEFT = '\x1b[D'
const ESC = '\x1b'
const SCREEN = readFileSync(join(__dirname, 'fixtures', 'cli-prompts', 'kilo-permission.txt'), 'utf8')

function resolve(answer: PaneAnswer, selectedChoice: number | null | undefined, agentKey = 'kilo') {
  return resolveAnswerKeys({ agentKey, displayStatus: 'awaiting', awaitingKind: 'permission', screen: SCREEN, answer, selectedChoice })
}

const allow: PaneAnswer = { kind: 'permission', choice: 'allow' }

describe.each(['kilo', 'opencode'])('%s: allow from wherever the highlight is', (agentKey) => {
  it('presses Enter on "Allow once" when it is highlighted', () => {
    expect(resolve(allow, 0, agentKey)).toEqual({ ok: true, keys: '\r', steps: ['\r'], selected: [0] })
  })

  it('moves left from "Allow always"', () => {
    expect(resolve(allow, 1, agentKey)).toEqual({ ok: true, keys: `${LEFT}\r`, steps: [LEFT, '\r'], selected: [1, 0] })
  })

  it('moves right (round the row) from "Reject", instead of pressing Enter on it', () => {
    expect(resolve(allow, 2, agentKey)).toEqual({ ok: true, keys: `${RIGHT}\r`, steps: [RIGHT, '\r'], selected: [2, 0] })
  })

  it('refuses when the highlight cannot be read', () => {
    expect(resolve(allow, null, agentKey).ok).toBe(false)
    expect(resolve(allow, undefined, agentKey).ok).toBe(false)
    expect(resolve(allow, 3, agentKey).ok).toBe(false)
  })

  it('deny is Esc, the prompt\'s own Reject, wherever the highlight is', () => {
    expect(resolve({ kind: 'permission', choice: 'deny' }, 1, agentKey)).toEqual({ ok: true, keys: ESC })
    expect(resolve({ kind: 'permission', choice: 'deny' }, null, agentKey)).toEqual({ ok: true, keys: ESC })
  })
})

describe('writing the steps', () => {
  it('stops before Enter when the highlight is not where it should be', async () => {
    const written: string[] = []
    const highlight = [2, 1] // the arrow landed on "Allow always", not "Allow once"
    const result = await writeAnswerSteps({
      steps: [RIGHT, '\r'],
      menu: SCREEN,
      read: () => ({ displayStatus: 'awaiting', screen: SCREEN }),
      write: async (data) => {
        written.push(data)
        return { ok: true }
      },
      gapMs: 0,
      checkStep: (i) => highlight[i] === [2, 0][i],
    })
    expect(result).toBe('prompt-changed')
    expect(written).toEqual([RIGHT])
  })

  it('writes every step while the highlight follows', async () => {
    const written: string[] = []
    const result = await writeAnswerSteps({
      steps: [RIGHT, '\r'],
      menu: SCREEN,
      read: () => ({ displayStatus: 'awaiting', screen: SCREEN }),
      write: async (data) => {
        written.push(data)
        return { ok: true }
      },
      gapMs: 0,
      checkStep: () => true,
    })
    expect(result).toEqual({ ok: true })
    expect(written).toEqual([RIGHT, '\r'])
  })
})
