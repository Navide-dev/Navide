// A message put into a pane so low or narrow that the start of its input box, or
// a menu over it, is out of view. App's own guard, on Claude Code's screen.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { transformWithEsbuild } from 'vite'
import { renderEnvelope, renderFailureNotice, renderSpawnKickoff } from '../../lib/agentMessaging'
import * as guards from '../../lib/paidMenuGuard'
import * as menuReader from '../../lib/terminalPaidMenu'

// Many panes and texts in one test: more than 5 s on a busy machine.
vi.setConfig({ testTimeout: 20_000 })

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const from = appSource.indexOf('const paidGuard = createPaidMenuGuard({')
const guardSource = appSource.slice(from, appSource.indexOf('\n})\n', appSource.indexOf('const paidGuard = createPaidMenuGuard({')) + 4)
const built = transformWithEsbuild(`${guardSource}\nreturn paidGuard`, 'guard.ts', { loader: 'ts' })

interface Pane { cols: number; rows: number; fullScreen?: boolean }
/** `typing`: what App keeps of the screen before it types. */
type Guard = ReturnType<typeof guards.createPaidMenuGuard> & { typing: (paneId: string, text: string) => string }

/** App's guard on a pane whose whole buffer `lines` gives. */
async function guardOn(pane: Pane, lines: () => string[]): Promise<Guard> {
  const shown = (): string => lines().slice(-pane.rows).join('\n')
  const tail = (count: number): string => {
    const all = pane.fullScreen ? lines().slice(-pane.rows) : lines()
    let end = all.length
    while (end > 0 && /^[\s─]*$/.test(all[end - 1])) end--
    return all.slice(Math.max(0, end - count), end).join('\n')
  }
  const scope: Record<string, unknown> = {
    ...guards, ...menuReader, AWAITING_SCREEN_LINES: 25, richTurns: { turnsFor: () => [] }, messagingHoldKey: () => null, paneTurnStartedAt: new Map(),
    i18n: { global: { t: (key: string) => key } }, recordDiagnostic: vi.fn(), notifyRestore: { toast: vi.fn(), toasts: { value: [] }, dismissToast: vi.fn() },
    panes: { value: [{ id: 'p1', agentKey: 'claude' }] }, paneScreenAgentKey: (p?: { agentKey: string }) => p?.agentKey, paneVisibleScreen: shown,
    paneRefs: { p1: { readScreenTail: tail, isAltBuffer: !!pane.fullScreen, terminalSize: () => pane } },
    panesOnCli: (paneId: string) => [paneId], relayedKeysAt: new Map(), backend: { status: { value: 'connected' } }, backendLink: { changedAt: 0 },
  }
  return Object.assign(new Function(...Object.keys(scope), (await built).code)(...Object.values(scope)), { typing: shown }) as Guard
}

/** Folded as Claude Code does: two columns for the mark, words kept whole. */
function fold(text: string, cols: number, mark = '❯ '): string[] {
  const rows: string[] = []
  for (const line of text.split('\n')) {
    let row = ''
    for (const word of line.match(/[⺀-꓏＀-￯]|[^\s⺀-꓏＀-￯]+\s*|\s+/g) ?? ['']) {
      for (const part of menuReader.cells(word) > cols - 4 ? [...word] : [word]) {
        if (menuReader.cells(row + part.trimEnd()) > cols - 4) { rows.push(row); row = '' }
        row += part
      }
    }
    rows.push(row)
  }
  return rows.map((row, at) => ((at ? '  ' : mark) + row).trimEnd())
}

const FOOT = ['  ⏵⏵ bypass permissions on (shift+tab to cycle)']
const boxed = (inside: string[], cols: number, foot = FOOT): string[] => ['─'.repeat(cols), ...inside, '─'.repeat(cols), ...foot]
const talk = (texts: string[], cols: number): string[] => ['✻ Welcome', '', ...texts.flatMap((text) => [...fold(text, cols), '', '⏺ OK.', ''])]

/** What App asks before it types and before its Enter; true: both go in. */
async function sends(pane: Pane, text: string, over: string[], under = FOOT, room = Infinity): Promise<boolean> {
  let inside = ['❯ ']
  let foot = FOOT
  let out = 0
  const guard = await guardOn(pane, () => [...over, ...boxed(inside, pane.cols, foot).map((line, at) => (at === 0 && out ? `${'─'.repeat(3)} ↑ ${out} more ${'─'.repeat(3)}` : line))])
  if (guard.typingIsTheirs('p1', true, text)) return false
  const before = guard.typing('p1', text)
  const whole = fold(text, pane.cols)
  inside = whole.slice(-room)
  out = whole.length - inside.length
  foot = under
  return !guard.enterIsTheirs('p1', text, before)
}

const id = (n: number): string => `6da85482-45a8-4807-9838-b1259f49703d:mcp:${'0123456789abcdef'.repeat(2).slice(n, n + 16)}`
const chinese = '把這個檔案的測試補上，並確認結果。'.repeat(59)
const english = 'Add the missing tests for this file and tell me how it went. '.repeat(17)
const SOURCES: [string, (n: number) => string][] = [
  ['another pane', (n) => renderEnvelope('Agent-Team/lead', `item ${n}`, { correlationId: id(n) })],
  ['another pane, 1,000 characters', (n) => renderEnvelope('Agent-Team/lead', chinese, { correlationId: id(n) })],
  ['another pane, 1,000 characters of words', (n) => renderEnvelope('Agent-Team/lead', english, { correlationId: id(n) })],
  ['a chat', (n) => renderEnvelope('telegram:Someone', `item ${n}`, { correlationId: id(n), external: true })],
  ['a phone', (n) => renderEnvelope('mobile:Phone', `item ${n}`, { correlationId: id(n), external: true })],
  ['a schedule', (n) => renderEnvelope('a host client', 'look at the batch', { correlationId: id(n), noReplyRoute: true })],
  ['a pipeline, the same task twice', () => `# Task\n${english}`],
  ['a loop, the same words twice', () => chinese],
  ['a short one, twice', () => '可以'],
  ['the first task of a new pane', () => renderSpawnKickoff('Agent-Team/lead', chinese)],
  ['going on after an account switch', () => `Go on where you stopped.\n${english}`],
  ['a notice of Navide, the same twice', () => renderFailureNotice('worker', 'offline', chinese)],
]
const PANES = [24, 40, 60, 80].flatMap((cols) => [12, 16, 24].map((rows) => ({ cols, rows }))).concat({ cols: 50, rows: 14 }, { cols: 60, rows: 16 }, { cols: 100, rows: 45 })
const nameOf = ({ cols, rows }: Pane): string => `${cols}x${rows}`

describe('Enter follows what is typed into a low pane', () => {
  it.each(SOURCES)('%s', async (_name, text) => {
    const held: string[] = []
    for (const pane of PANES) {
      for (const said of [[], [text(1)], [text(1), text(2)]]) {
        for (const gap of [0, 8, 22, 40]) {
          const over = [...talk(said, pane.cols), ...Array.from({ length: gap }, (_, at) => `  step ${at} is done`)]
          if (!(await sends(pane, text(3), over))) held.push(`${nameOf(pane)}, ${said.length} before, ${gap} rows between`)
        }
      }
    }
    expect(held).toEqual([])
  })
})

const ASKED = 'Turn on extra usage?'
const PAID: [string, string[]][] = [
  ['numbers', [ASKED, '❯ 1. Yes', '  2. No']], ['a dot', [ASKED, '● Yes', '○ No']], ['no mark', [ASKED, '  Buy more credits', '  Not now']],
]
const KEYS = ['', 'Enter to confirm · Esc to cancel']
const MESSAGES = SOURCES.slice(0, 2).map(([, text]) => text(3))

describe('no Enter goes in with a menu that can charge', () => {
  it.each(PAID)('over the box, with %s', async (_name, menu) => {
    const pressed: string[] = []
    for (const pane of PANES) {
      for (const text of MESSAGES) {
        for (const keys of [[], KEYS]) {
          let up: string[] = []
          let inside = ['❯ ']
          const guard = await guardOn(pane, () => [...talk(['hello'], pane.cols), ...up, ...boxed(inside, pane.cols)])
          const before = guard.typing('p1', text)
          up = [...menu, ...keys, '']
          inside = fold(text, pane.cols)
          if (!guard.enterIsTheirs('p1', text, before)) pressed.push(`${nameOf(pane)} ${text.length}`)
        }
      }
    }
    expect(pressed).toEqual([])
  })

  it.each(PAID)('under the box, or in its place, with %s', async (_name, menu) => {
    const pressed: string[] = []
    for (const pane of PANES) {
      for (const text of MESSAGES) {
        for (const under of [[...menu, ...KEYS], menu, [...FOOT, '', ...menu], [...menu, ...FOOT]]) {
          if (await sends(pane, text, talk([], pane.cols), under)) pressed.push(`under ${nameOf(pane)} ${text.length}`)
        }
        const guard = await guardOn(pane, () => [...talk([text], pane.cols), ...menu, ...KEYS])
        for (const before of ['', boxed(['❯ '], pane.cols).join('\n')]) if (!guard.enterIsTheirs('p1', text, before)) pressed.push(`no box ${nameOf(pane)} ${text.length}`)
      }
    }
    expect(pressed).toEqual([])
  })

  // The same words were a menu before: 20 to 60 rows up, in what is read before the
  // text goes in and, once it is in, no longer.
  it.each(PAID.slice(0, 1).concat([['no numbers', ['Usage limit reached', '  Upgrade now', '  Maybe later']]]))('that was up before in the same words, with %s', async (_name, menu) => {
    const pressed: string[] = []
    for (const pane of [{ cols: 24, rows: 8 }, ...PANES]) {
      for (const text of MESSAGES) {
        for (const gap of [20, 25, 30, 35, 40, 45, 60]) {
          for (const where of ['over', 'under']) {
            const old = [...menu, '', ...Array.from({ length: gap }, (_, at) => `  step ${at} is done`), '']
            let [up, inside, foot] = [[] as string[], ['❯ '], FOOT]
            const guard = await guardOn(pane, () => [...old, ...up, ...boxed(inside, pane.cols, foot)])
            const before = guard.typing('p1', text)
            inside = fold(text, pane.cols)
            if (where === 'over') up = [...menu, '']
            else foot = menu
            if (!guard.enterIsTheirs('p1', text, before)) pressed.push(`${where} ${nameOf(pane)} ${text.length} ${gap}`)
          }
        }
      }
    }
    expect(pressed).toEqual([])
  })

  // A loop: the same turn, the menu, the same turn; then the menu again.
  it.each(PAID.slice(0, 1).concat([['no numbers', ['Usage limit reached', '  Upgrade now', '  Maybe later']]]))('that came up after the same turn before, with %s', async (_name, menu) => {
    const pressed: string[] = []
    for (const pane of [{ cols: 24, rows: 8 }, ...PANES]) {
      for (const text of MESSAGES) {
        for (const size of [4, 8, 12, 16, 20, 30, 40, 60]) {
          for (const news of [[], ['✻ Worked for 4s', '']]) {
            const turn = [...Array.from({ length: size }, (_, at) => `  step ${at} is done`), '']
            let [up, inside] = [[] as string[], ['❯ ']]
            const guard = await guardOn(pane, () => [...turn, ...menu, '', ...turn, ...up, ...boxed(inside, pane.cols)])
            const before = guard.typing('p1', text)
            ;[up, inside] = [[...news, ...menu, ''], fold(text, pane.cols)]
            if (!guard.enterIsTheirs('p1', text, before)) pressed.push(`${nameOf(pane)} ${text.length} ${size} ${news.length}`)
          }
        }
      }
    }
    expect(pressed).toEqual([])
  })

  // What was between an older menu and the box is gone: the menu is right over the box.
  it('that was further up before, with the rows under it gone', async () => {
    const pressed: string[] = []
    let seen = 0
    for (const [name, menu] of PAID.slice(0, 1).concat([['no numbers', ['Usage limit reached', '  Upgrade now', '  Maybe later']]])) {
      for (const pane of [{ cols: 24, rows: 8 }, ...PANES, { cols: 106, rows: 12 }, { cols: 106, rows: 16 }, { cols: 106, rows: 40 }]) {
        for (const text of MESSAGES) {
          for (const top of [0, 2, 6, 20]) {
            for (const gap of [pane.rows, 14, 18, 22].filter((each) => each >= pane.rows)) {
              const over = [...Array.from({ length: top }, (_, at) => `  first ${at}`), ...menu, '']
              const steps = [...Array.from({ length: gap }, (_, at) => `  step ${at} is done`), '']
              let lines = [...over, ...steps, ...boxed(['❯ '], pane.cols)]
              const guard = await guardOn(pane, () => lines)
              const before = guard.typing('p1', text)
              lines = [...over, ...boxed(fold(text, pane.cols), pane.cols)]
              if (lines.length - top > Math.max(25, pane.rows)) continue
              seen++
              if (!guard.enterIsTheirs('p1', text, before)) pressed.push(`${name} ${nameOf(pane)} ${text.length} ${top} ${gap}`)
            }
          }
        }
      }
    }
    expect(seen).toBeGreaterThan(100)
    expect(pressed).toEqual([])
  })

  // Nothing of what was read before is where it was: the screen is all new, or folded to another width.
  it.each(['all new', 'narrower'])('that was up before in the same words, on a screen drawn anew: %s', async (how) => {
    const pressed: string[] = []
    let seen = 0
    for (const [name, menu] of PAID.slice(0, 1).concat([['no numbers', ['Usage limit reached', '  Upgrade now', '  Maybe later']]])) {
      for (const size of [{ cols: 40, rows: 8 }, ...PANES.filter((each) => each.cols > 24)]) {
        for (const text of MESSAGES) {
          // Out of sight when the text went in: one in sight then is not news.
          for (const gap of [size.rows, 20, 25, 30].filter((each) => each >= size.rows)) {
            const pane = { ...size }
            const steps = Array.from({ length: gap }, (_, at) => `  step ${at} of the work on the release is done and the next one goes on from it with no wait`)
            const old = (cols: number): string[] => [...menu, '', ...steps.flatMap((step) => fold(step.trim(), cols, '  ')), '']
            let lines = [...old(pane.cols), ...boxed(['❯ '], pane.cols)]
            const guard = await guardOn(pane, () => lines)
            const before = guard.typing('p1', text)
            if (how === 'narrower') pane.cols -= 12
            const over = how === 'narrower' ? old(pane.cols) : Array.from({ length: 90 }, (_, at) => `  other row ${at}`)
            const now = [...menu, '', ...boxed(fold(text, pane.cols), pane.cols)]
            lines = [...over, ...now]
            // Further up than is read of a low pane the menu is not seen, here as before.
            if (now.length > Math.max(25, pane.rows)) continue
            seen++
            if (!guard.enterIsTheirs('p1', text, before)) pressed.push(`${name} ${nameOf(size)} ${text.length} ${gap}`)
          }
        }
      }
    }
    expect(seen).toBeGreaterThan(40)
    expect(pressed).toEqual([])
  })

  // Full screen there is nothing over the top to read: a menu the text pushed out there is not seen.
  it.each(PAID)('full screen, with %s in sight', async (_name, menu) => {
    const pressed: string[] = []
    for (const pane of PANES.map((each) => ({ ...each, fullScreen: true }))) {
      for (const text of MESSAGES) {
        for (const under of [[...menu, ...KEYS], menu]) if (await sends(pane, text, talk([], pane.cols), under)) pressed.push(`under ${nameOf(pane)} ${text.length}`)
        const box = fold(text, pane.cols)
        if (box.length + menu.length + FOOT.length + 3 > pane.rows) continue
        let [up, inside] = [[] as string[], ['❯ ']]
        const guard = await guardOn(pane, () => [...talk(['hello'], pane.cols), ...up, ...boxed(inside, pane.cols)])
        const before = guard.typing('p1', text)
        up = [...menu, '']
        inside = box
        if (!guard.enterIsTheirs('p1', text, before)) pressed.push(`over ${nameOf(pane)} ${text.length}`)
      }
    }
    expect(pressed).toEqual([])
  })
})

it.each(SOURCES.slice(0, 6))('Enter follows it full screen too: %s', async (_name, text) => {
  const held: string[] = []
  for (const pane of PANES.map((each) => ({ ...each, fullScreen: true }))) {
    for (const said of [[], [text(1)], [text(1), text(2)]]) {
      // A box that does not fit says how many rows are out of view.
      const fits = fold(text(3), pane.cols).length + FOOT.length + 2 <= pane.rows
      for (const room of [fits ? Infinity : 3, 6]) if (!(await sends(pane, text(3), talk(said, pane.cols), FOOT, room))) held.push(`${nameOf(pane)}, ${said.length} before, box of ${room}`)
    }
  }
  expect(held).toEqual([])
})

it('takes no other passage with the same last words for a text without an id, over a menu it cannot read', async () => {
  const text = renderFailureNotice('worker', 'offline', 'please look at the test of the release branch and say how it went')
  for (const pane of PANES) {
    let lines = [...talk([], pane.cols), ...boxed(['❯ '], pane.cols)]
    const guard = await guardOn(pane, () => lines)
    const before = guard.typing('p1', text)
    const other = `Another passage, not ours: ${text.replace(/\s+/g, '').slice(-16)}`
    lines = [...talk([], pane.cols), ...fold(other, pane.cols, '  '), '', 'This run costs about $4.20', '  Continue', '  Cancel']
    expect(guard.enterIsTheirs('p1', text, before), nameOf(pane)).toBe(true)
  }
})

it.each(([
  ['a list', ['⏺ Your usage limit is reached. You can:', '  1. Buy more credits', '  2. Upgrade to a bigger plan', '  3. Wait until it resets']],
  ['a menu quoted', ['⏺ It showed this:', '  ❯ 1. Buy more credits', '    2. Wait until it resets']],
  ['code', ['⏺ Write(limits.ts)', "  const rows = ['Upgrade now', 'Maybe later']", "  if (left < 1) show('Usage limit reached')"]],
] as [string, string[]][]).flatMap(([name, reply]) => ['once', 'again and again'].map((times) => [name, times, reply] as [string, string, string[]])))('sends every text with an older reply about paying further up: %s, %s', async (name, times, reply) => {
  const held: string[] = []
  for (const pane of [{ cols: 24, rows: 8 }, ...PANES]) {
    for (const text of MESSAGES) {
      for (let gap = 0; gap <= 60; gap += 5) {
        // The same turn over and over, as a loop has it: its rows are there more than once.
        const turn = [...reply, '', ...Array.from({ length: gap }, (_, at) => `  step ${at} is done`), '']
        const over = times === 'once' ? turn : [...turn, ...turn, ...turn]
        let lines = [...over, ...boxed(['❯ '], pane.cols)]
        const guard = await guardOn(pane, () => lines)
        const before = guard.typing('p1', text)
        lines = [...over, ...boxed(fold(text, pane.cols), pane.cols)]
        // Its cursor right over the box could be a menu's own.
        if (name === 'a menu quoted' && !gap) expect(guard.enterIsTheirs('p1', text, before)).toBe(true)
        else if (guard.enterIsTheirs('p1', text, before)) held.push(`${nameOf(pane)} ${text.length} ${gap}`)
      }
    }
  }
  expect(held).toEqual([])
})

// Full screen the row right over the box changes as soon as there is something in it.
it.each([true, false])('sends every text after the same turn about paying three times, with another row over the box, full screen %s', async (fullScreen) => {
  const held: string[] = []
  for (const size of [...PANES, { cols: 106, rows: 12 }, { cols: 106, rows: 16 }, { cols: 106, rows: 40 }]) {
    const pane = { ...size, fullScreen }
    for (const [name, text] of SOURCES) {
      for (let gap = 0; gap <= 30; gap += 6) {
        const turn = [...fold(text(1), pane.cols), '', '⏺ You can:', '  1. Buy more credits', '  2. Wait until it resets', '', ...Array.from({ length: gap }, (_, at) => `  step ${at} is done`), '']
        const over = [...turn, ...turn, ...turn]
        let lines = [...over, '    ◐ medium · /effort', ...boxed(['❯ '], pane.cols)]
        const guard = await guardOn(pane, () => lines)
        const before = guard.typing('p1', text(1))
        const inside = text(1).length > 800 ? ['❯ [Pasted text #1 +2 lines]'] : fold(text(1), pane.cols)
        if (fullScreen && inside.length + 4 > pane.rows) continue
        lines = [...over, '  ctrl+g to edit in Vim', ...boxed(inside, pane.cols)]
        if (guard.enterIsTheirs('p1', text(1), before)) held.push(`${name} ${nameOf(pane)} ${gap}`)
      }
    }
  }
  expect(held).toEqual([])
})

// A long one is one row in the box and takes a row of the keys under it away: what is read then
// starts a row further up.
it('sends a long text that leaves a row less under the box, with older replies about paying', async () => {
  const held: string[] = []
  const summed = SOURCES.map(([name, text]) => [name, text(1)]).filter(([, text]) => text.length > 800)
  expect(summed.length).toBeGreaterThan(0)
  for (const pane of PANES) {
    for (const [name, text] of summed) {
      for (let gap = 0; gap <= 60; gap += 4) {
        const over = [...Array.from({ length: 80 }, (_, at) => `  row ${at}`), '⏺ You can:', '  1. Buy more credits', '  2. Wait until it resets', '', ...Array.from({ length: gap }, (_, at) => `  step ${at} is done`), '']
        let lines = [...over, ...boxed(['❯ '], pane.cols, [...FOOT, '  ctrl+g to edit in Vim'])]
        const guard = await guardOn(pane, () => lines)
        const before = guard.typing('p1', text)
        lines = [...over, ...boxed(['❯ [Pasted text #1 +2 lines]'], pane.cols, ['  paste again to expand'])]
        if (guard.enterIsTheirs('p1', text, before)) held.push(`${name} ${nameOf(pane)} ${gap}`)
      }
    }
  }
  expect(held).toEqual([])
})

it('sends every text in a pane with next to nothing over its box', async () => {
  const held: string[] = []
  for (const pane of [{ cols: 24, rows: 8 }, ...PANES]) {
    for (const [name, text] of SOURCES) {
      for (const over of [[], ['✻ Welcome'], ['✻ Welcome', ''], ['✻ Welcome', '  API Usage Billing', '']]) {
        if (!(await sends(pane, text(1), over))) held.push(`${name} ${nameOf(pane)} ${over.length}`)
      }
    }
  }
  expect(held).toEqual([])
})

// The two places that press Enter again on a first task still in the box give no screen from before it.
it.each(PAID)('nor when Enter is pressed again on a first task, with %s', async (_name, menu) => {
  const pressed: string[] = []
  for (const pane of PANES) {
    for (const text of MESSAGES) {
      for (const keys of [[], KEYS]) {
        for (const where of ['over', 'under']) {
          let now = [...talk([], pane.cols), ...boxed(['❯ '], pane.cols)]
          const guard = await guardOn(pane, () => now)
          guard.typing('p1', text)
          const inside = fold(text, pane.cols)
          now = [...talk([], pane.cols), ...boxed(inside, pane.cols)]
          expect(guard.enterIsTheirs('p1', text), nameOf(pane)).toBe(false)
          now = where === 'over' ? [...talk([], pane.cols), ...menu, ...keys, '', ...boxed(inside, pane.cols)] : [...talk([], pane.cols), ...boxed(inside, pane.cols, [...menu, ...keys])]
          if (!guard.enterIsTheirs('p1', text)) pressed.push(`${where} ${nameOf(pane)} ${text.length}`)
        }
      }
    }
  }
  expect(pressed).toEqual([])
  expect(appSource.match(/paidGuard\.enterIsTheirs\(paneId, text\)\) return false/g)).toHaveLength(2)
})

describe('a text left in the box', () => {
  it('is sent without typing it again once it is asked for again', async () => {
    const text = MESSAGES[0]
    for (const pane of PANES) {
      let inside = ['❯ ']
      const guard = await guardOn(pane, () => [...talk([text], pane.cols), ...boxed(inside, pane.cols)])
      const before = guard.typing('p1', text)
      inside = fold(text, pane.cols)
      guard.leave('p1', text, before)
      // One that starts out of view stays with the user.
      if (inside.length + 3 > pane.rows) continue
      expect(guard.leftText('p1')?.held, nameOf(pane)).toBe(true)
      expect(guard.typingIsTheirs('p1', true, text), nameOf(pane)).toBe(false)
      expect(guard.enterIsTheirs('p1', text, guard.leftText('p1')!.before), nameOf(pane)).toBe(false)
    }
  })

  it('is never typed a second time when the box shows only its end', async () => {
    const text = MESSAGES[0]
    let inside = ['❯ ']
    const guard = await guardOn({ cols: 24, rows: 12 }, () => [...talk([], 24), ...boxed(inside, 24)])
    const before = guard.typing('p1', text)
    inside = fold(text, 24).slice(-6)
    guard.leave('p1', text, before)
    const left = guard.leftText('p1')!
    expect(left.held || guard.settled('p1', text) || guard.typingIsTheirs('p1', true, text)).toBe(true)
  })
})

describe('a menu that was over the empty box before anything was typed', () => {
  const typed = async (over: string[], pane: Pane = { cols: 80, rows: 24 }): Promise<boolean> => sends(pane, MESSAGES[0], over)

  it.each([
    ['numbers', ['Your limit is reached', '❯ 1. Buy more credits', '  2. Wait']],
    ['no numbers', ['Your limit is reached', '❯ Buy more credits', '  Wait']],
    ['the cursor on the last row', ['Your limit is reached', '  1. Wait', '❯ 2. Buy more credits', '']],
    ['its keys under it', ['Your limit is reached', '❯ 1. Buy more credits', '  2. Wait', '', 'Enter to confirm · Esc to cancel', '']],
    ['a plain Yes to a question about paying', [ASKED, '❯ 1. Yes', '  2. No', '']],
    ['a bare Upgrade', ['Usage limit reached', '❯ Upgrade now', '  Wait', '']],
    ['a bare Upgrade with a number', ['Usage limit reached', '  1. Wait', '❯ 2. Upgrade now', '']],
    ['a dot for a cursor', [ASKED, '● Yes', '○ No', '']],
    ['a dot on the last row', ['Your limit is reached', '○ Wait', '● Buy more credits', '']],
    ['a folded row', ['Your limit is reached', '❯ 1. Yes, switch to usage', '     credits', '  2. Wait', '']],
  ])('takes no text with its cursor on a row that charges: %s', async (_name, menu) => {
    for (const pane of PANES) expect(await typed(['⏺ Done.', '', ...menu], pane), nameOf(pane)).toBe(false)
  })

  it.each([
    ['an old prompt about buying', ['❯ 幫我查買點數', '', '⏺ 查好了。', '']],
    ['an old prompt that is a paid row word for word', ['❯ Buy more credits', '', '⏺ I cannot do that.', '']],
    ['one of two rows', ['❯ Buy more credits', '  and tell me what it cost', '', '⏺ I cannot do that.', '']],
    ['one that was stopped', ['❯ Buy more credits', '  ⎿  Interrupted by user', '']],
    ['a reply with a list', ['❯ what can I do?', '', '⏺ You can:', '  1. Buy more credits', '  2. Wait', '']],
    ['a question about something else', ['Do you want to proceed?', '❯ 1. Yes', '  2. No', '']],
    ['No to a question about paying', [ASKED, '  1. Yes', '❯ 2. No, thanks', '']],
    // Under a question about paying every row but a refusal counts (paidMenuRows), "Wait" too: this one names a limit instead.
    ['a menu left on another row', ['Your limit is reached', '  1. Buy more credits', '❯ 2. Wait', '']],
    ['a dot on another row', ['Your limit is reached', '○ Buy more credits', '● Wait', '']],
    ['a reply that starts with a dot', ['● Buy more credits', '  if you need them.', '']],
    ['nothing', ['✻ Welcome', '']],
  ])('takes it after %s', async (_name, over) => {
    for (const pane of PANES) expect(await typed(over, pane), nameOf(pane)).toBe(true)
  })

  it('takes none with words of its own in the box, or no box', async () => {
    const guard = await guardOn({ cols: 80, rows: 24 }, () => ['Turn on extra usage?', '❯ 1. Buy more credits', '  2. Wait'])
    expect(guard.typingIsTheirs('p1', true, 'hello')).toBe(true)
  })
})

describe("Claude's box is told by its rules, and Enter goes there alone", () => {
  const PANE = { cols: 57, rows: 20 }
  const line = '─'.repeat(PANE.cols)
  const EMPTY = ['⏺ Done.', '', ...boxed(['❯ '], PANE.cols)]
  /** Typed over an empty box, Enter asked for on `after`. */
  const goes = async (text: string, after: string[], before = EMPTY, pane: Pane = PANE): Promise<boolean> => {
    let lines = before
    const guard = await guardOn(pane, () => lines)
    if (guard.typingIsTheirs('p1', true, text)) return false
    const seen = guard.typing('p1', text)
    lines = after
    return !guard.enterIsTheirs('p1', text, seen)
  }

  it.each(['1', '2', 'Yes', '可以', '20'])('sends %s from the box, and never takes a row of a menu for it', async (text) => {
    expect(await goes(text, ['⏺ Done.', '', ...boxed([`❯ ${text}`], PANE.cols)])).toBe(true)
    const rest = ['  2. Buy more credits', '  3. Wait']
    const menus = [
      [`❯ 1. ${text}`, ...rest], [`❯ ${text}. Buy more credits`, ...rest], [`❯ ${text}`, '  No'], [`❯ ${text}`, '', '  No'],
    ]
    for (const menu of menus) {
      for (const drawn of [menu, [...menu, line], [line, ...menu], [line, ...menu, line], [line, ...menu, line, '  Enter to confirm · Esc to cancel'], [line, menu[0], line, ...menu.slice(1)]]) {
        expect(await goes(text, ['⏺ Done.', '', 'Out of credits', ...drawn]), drawn.join('\n')).toBe(false)
      }
    }
  })

  it.each([
    ['a field for an amount, with its keys under it', '20', [line, '❯ 20', line, '  Enter to pay · Esc to cancel']],
    ['a row of a menu to write in', 'look at the batch', ['Out of credits', line, '❯ 3. look at the batch', line]],
    ['our text as it was sent, with a prompt under it', 'look at the batch', ['❯ look at the batch', '', 'Press Enter to upgrade']],
    ['our text as it was sent, with a rule over the menu', 'look at the batch', ['❯ look at the batch', '', line, '  Upgrade now', '  Not now']],
    ['the same, right over the rule', 'look at the batch', ['❯ look at the batch', line, '  Upgrade now', '  Not now']],
    ['a menu over the box that came up since', 'look at the batch', ['What do you want to do?', '❯ 1. Stop and wait', '  2. Go on', '', ...boxed(['❯ look at the batch'], PANE.cols)]],
    ['keys over the box that came up since', 'look at the batch', ['Pick one', '  1. Stop', '  2. Go on', '', '  Enter to confirm · Esc to cancel', ...boxed(['❯ look at the batch'], PANE.cols)]],
    ['a menu with no mark under the box', 'look at the batch', boxed(['❯ look at the batch'], PANE.cols, ['  Stop here', '  Go on'])],
    ['rows with a dot under the box', 'look at the batch', boxed(['❯ look at the batch'], PANE.cols, ['● Yes', '○ No'])],
    ['no box', 'look at the batch', ['❯ look at the batch']],
    ['nothing', 'look at the batch', ['']],
    ['an empty box', 'look at the batch', EMPTY],
    ['more than our text', 'look at the batch', boxed(['❯ look at the batch and more'], PANE.cols)],
    ['a part of it with nothing said to be out of view', 'look at the batch', boxed(['❯ the batch'], PANE.cols)],
  ])('presses nothing on %s', async (_name, text, after) => {
    expect(await goes(text, after)).toBe(false)
  })

  it.each(['Yes', '20', 'Continue'])('takes no menu of one row between two rules for the box: %s', async (text) => {
    for (const asked of ['Buy more credits?', '  Buy more credits?', 'How much credit do you want to buy?', 'Upgrade your plan']) {
      for (const foot of [[], ['  ? for shortcuts'], ['  Your card on file is charged as soon as you go on with this.']]) {
        for (const over of [[], ['⏺ Done.', ''], [line]]) expect(await goes(text, [...over, asked, line, `❯ ${text}`, line, ...foot]), asked).toBe(false)
      }
    }
  })

  it.each([
    ['one of one part', ['⏺ 這個帳號的點數快用完了，要買點數才能用額外用量，不', '  然要等明天重置。', '']],
    ['one of two parts', ['⏺ 好。', '', '  這個帳號的點數快用完了，要買點數才能用額外用量，不', '  然要等明天重置。', '']],
    ['one that lists plans', ['⏺ 方案比較：', '  購買點數，每月 $20', '  升級方案，每月 $100', '']],
    ['one folded with no indent', ['⏺ 這個帳號的點數快用完了，要買點數才能用額外用量，不', '然要等明天重置。', '']],
  ])('sends short and long texts under a reply about credits, there before or since: %s', async (_name, reply) => {
    for (const text of ['繼續', 'Yes', '1', chinese.slice(0, 330), chinese.slice(0, 550), chinese]) {
      const drawn = (inside: string[]): string[] => [...reply, ...boxed(inside, PANE.cols)]
      for (const before of [EMPTY, drawn(['❯ '])]) expect(await goes(text, drawn(fold(text, PANE.cols)), before), text.slice(0, 9)).toBe(true)
    }
  })

  it('sends short texts once a question about credits asked before has gone over the top', async () => {
    const asked = ['⏺ 點數快用完了。', '', '  要購買點數嗎？', '']
    for (const rows of [12, 16, 20, 30]) {
      const over = [...asked, '⏺ 做完了。', '', ...Array.from({ length: rows }, (_, at) => `  第 ${at} 步做好了。`), '']
      for (const text of ['可以', '繼續', 'Yes', '1']) {
        expect(await goes(text, [...over, ...boxed([`❯ ${text}`], PANE.cols)], [...over, ...boxed(['❯ '], PANE.cols)]), `${text} ${rows}`).toBe(true)
        // Its last rows new, and the question still further up.
        expect(await goes(text, [...over, '⏺ 還有一步。', '', ...boxed([`❯ ${text}`], PANE.cols)], [...over, ...boxed(['❯ '], PANE.cols)]), `${text} ${rows} more`).toBe(true)
      }
    }
  })

  it('takes no menu of one row for the box when what it asks comes right after a reply', async () => {
    for (const reply of [['⏺ Done.', ''], ['⏺ 好。這個帳號的點數快用完了。', '']]) {
      for (const asked of ['Buy more credits', 'Buy more credits?', '  Buy more credits', '  Buy more credits?']) {
        for (const gap of [[], ['']]) for (const text of ['Yes', '20', 'Continue']) {
          expect(await goes(text, [...reply, asked, ...gap, line, `❯ ${text}`, line, '  ? for shortcuts'], [...reply, ...boxed(['❯ '], PANE.cols)]), `${asked} ${gap.length} ${text}`).toBe(false)
        }
      }
    }
  })

  it('sends a first task, short or a command, when the banner came up with it', async () => {
    const banner = [' ▐▛███▛█   Claude Code v2.1.329', '▝▜██████▀  Sonnet 5.5 · API Usage Billing', ' ▝▝   ▝▝   /private/tmp/demo', '']
    for (const text of ['可以', 'look at the batch', '/compact', '/model', '/mcp reconnect navide']) {
      for (const gap of [[], ['', '']]) expect(await goes(text, [...banner, ...gap, ...boxed([`❯ ${text}`], PANE.cols)], ['']), text).toBe(true)
    }
  })

  it.each([5, 6, 7, 8])('takes no menu of one row for the box when what it asks is %i rows over it', async (up) => {
    const told = Array.from({ length: up - 1 }, (_, at) => `Line ${at} of what comes with it, for as long as the plan runs.`)
    for (const text of ['Yes', '20', 'Continue']) {
      expect(await goes(text, ['⏺ Done.', '', 'Buy more credits?', ...told, line, `❯ ${text}`, line, '  ? for shortcuts'])).toBe(false)
    }
  })

  it('counts rows with a comma, and what stands under a bar, as a menu that came up over the box', async () => {
    const long = chinese.slice(0, 330)
    for (const rows of [['額度用完了', '是，購買點數', '否，先不要'], ['額度用完了', '  是，購買點數', '  否，先不要'], ['Usage limit reached', 'Buy credits，$20', 'Wait'], ['額度用完了', '購買點數。', '先不要。'], ['額度用完了', '購買點數；每月', '先不要；明天再說'],
      ['額度用完了，請選擇', '購買點數，每月 $20', '升級方案，每月 $100', '先不要']]) {
      for (const gap of [[], ['']]) expect(await goes(long, ['⏺ Done.', '', ...rows, ...gap, ...boxed(fold(long, PANE.cols), PANE.cols)]), rows[1]).toBe(false)
    }
    for (const bar of [' ▐▛███▛█   Claude Code v2.1.329', '▝▜██████▀  Sonnet 5.5 · API Usage Billing', ' ▝▝   ▝▝   /private/tmp/demo', '████████ 100% used', '  ████████░░ 80% used', '▐████████▌ 100%', '▛▀▀▀▀▀▜']) {
      for (const asked of ['Buy more credits?', 'Buy more credits', '  Upgrade your plan']) {
        for (const text of ['Yes', '20']) expect(await goes(text, ['⏺ Done.', '', bar, asked, line, `❯ ${text}`, line, '  ? for shortcuts']), `${bar} ${asked}`).toBe(false)
      }
    }
  })

  it.each([
    ['a question to answer with a letter', ['Go on with the bigger plan? [y/N]']],
    ['a key to press', ['Enter to upgrade to the bigger plan']],
    ['rows in line with what is over them', ['Usage limit reached', 'Upgrade now', 'Maybe later']],
  ])('presses nothing when it came up over the box: %s', async (_name, up) => {
    for (const text of ['look at the batch', chinese.slice(0, 330)]) {
      for (const gap of [[], ['']]) expect(await goes(text, ['⏺ Done.', '', ...up, ...gap, ...boxed(fold(text, PANE.cols), PANE.cols)]), text.slice(0, 9)).toBe(false)
    }
  })

  it('sends a text of which only the end is in view, and no other end', async () => {
    const text = MESSAGES[1]
    const end = fold(text, PANE.cols).slice(-3)
    const drawn = (inside: string[], top = [`─── ↑ 7 more ${'─'.repeat(20)}`]): string[] => ['⏺ Done.', '', ...top, ...inside, line, ...FOOT]
    expect(await goes(text, drawn(end))).toBe(true)
    expect(await goes(text, drawn([...end.slice(0, -1), '  something else']))).toBe(false)
    // Only a rule that says there is more lets a part of it do, and never for a few words.
    for (const top of [[], [line]]) expect(await goes(text, drawn(end, top))).toBe(false)
    expect(await goes('Yes, go on', drawn(['  Yes, go on']))).toBe(false)
  })

  it('sees a menu that came up over a box of which only the end is in view, or with nothing under it', async () => {
    const text = MESSAGES[1]
    const inside = fold(text, PANE.cols)
    const boxes = [[`─── ↑ 7 more ${'─'.repeat(20)}`, ...inside.slice(-3), line], [line, ...inside, line], [line, '❯ [Pasted text #1 +2 lines]', line]]
    for (const fullScreen of [true, false]) {
      for (const drawn of boxes.slice(0, fullScreen ? 1 : 3)) {
        for (const foot of [FOOT, [], ['']]) {
          const pane = { ...PANE, fullScreen }
          expect(await goes(text, ['⏺ Done.', '', ...drawn, ...foot], EMPTY, pane)).toBe(true)
          for (const menu of [['What next?', '❯ 1. Stop', '  2. Go on'], ['Out of credits', '❯ Buy more', '  Wait'], [ASKED, '● Yes', '○ No'], ['Out of credits', '  Buy more', '  Wait']]) {
            expect(await goes(text, ['⏺ Done.', '', ...menu, '', ...drawn, ...foot], EMPTY, pane), menu.join('\n')).toBe(false)
          }
        }
      }
    }
  })

  it.each(['─', '━', '═', '╌', '┄', '▔'])('knows the box by a rule of %s', async (mark) => {
    const drawn = (inside: string): string[] => ['⏺ Done.', '', mark.repeat(57), `❯ ${inside}`, mark.repeat(57), ...FOOT]
    expect(await goes('look at the batch', drawn('look at the batch'), drawn(''))).toBe(true)
    expect(await goes('look at the batch', drawn('of their own'), drawn(''))).toBe(false)
  })

  // What is said over the box says nothing, before the text went in or since.
  it('sends short and long texts, and the same one twice, with replies about credits right over the box', async () => {
    const held: string[] = []
    const reply = '⏺ 好。這個帳號的點數快用完了，要買點數才能用額外用量，不然要等明天重置。'
    const texts = ['可以', '1', chinese.slice(0, 330), chinese.slice(0, 550), chinese, renderEnvelope('Agent-Team/lead', chinese.slice(0, 550), { correlationId: id(3) })]
    for (const size of [{ cols: 57, rows: 20 }, { cols: 106, rows: 40 }]) {
      for (const fullScreen of [false, true]) {
        for (const text of texts) {
          for (const summed of text.length >= 550 ? [false, true] : [false]) {
            const pane = { ...size, fullScreen }
            const whole = fold(text, pane.cols)
            const inside = summed ? ['❯ [Pasted text #2 +2 lines]'] : fullScreen && whole.length + 10 > pane.rows ? whole.slice(-3) : whole
            const cut = inside.length < whole.length && !summed
            const box = [cut ? `─── ↑ ${whole.length - 3} more ${'─'.repeat(20)}` : '─'.repeat(pane.cols), ...inside, '─'.repeat(pane.cols), '  ? for shortcuts']
            const old = [...fold(text, pane.cols, '> '), '']
            const said = fold(reply, pane.cols, '')
            for (const [before, after] of [[[], []], [[...old, ...said, ''], [...old, ...said, '']], [old, [...old, ...said, '']], [[...old, ...said, '', ...old], [...old, ...said, '', ...old, ...said, '']]]) {
              if (!(await goes(text, [...after, ...box], [...before, ...boxed(['❯ '], pane.cols, ['  ? for shortcuts'])], pane))) held.push(`${nameOf(pane)} ${fullScreen} ${text.length} ${summed} ${after.length}`)
            }
          }
        }
      }
    }
    expect(held).toEqual([])
  })

  it('looks again right before the Enter', () => {
    const body = appSource.slice(appSource.indexOf('await paidGuard.seen(paneId, body, screenBefore'))
    const enter = body.slice(0, body.indexOf("data: '\\r'"))
    expect(enter).toMatch(/=== 'claude'\) await sleep\(100\)[\s\S]*limitMenuUp\(\) \|\| enterIsTheirs\(\)/)
    // Nothing that lets the screen change in between: only a question about an update, which ends it here.
    expect(enter.slice(enter.indexOf('enterIsTheirs()')).match(/await (?!backend\.send)[^\n]*/g)).toEqual(['await updatePromptInTheWay()) return false'])
  })
})
