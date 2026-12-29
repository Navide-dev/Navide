// @vitest-environment happy-dom
// An answer to a run's question that meets Claude's own list of options. Claude
// takes it, pasted, into the row for one's own words, with its cursor on it; one
// Enter then submits it. Into anything else no Enter goes.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { transformWithEsbuild } from 'vite'
import * as accountMismatch from '../../lib/accountMismatch'
import * as claudeLimitMenu from '../../lib/claudeLimitMenu'
import * as cliAwaitingInput from '../../lib/cliAwaitingInput'
import * as cliCoordination from '../../lib/cliCoordination'
import * as injectChunkSend from '../../lib/injectChunkSend'
import * as injectEcho from '../../lib/injectEcho'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import * as paneAnswerKeys from '../../lib/paneAnswerKeys'
import * as resumeMenuAuto from '../../lib/resumeMenuAuto'
import * as sessionMarkerTurn from '../../lib/sessionMarkerTurn'
import * as startupPrompts from '../../lib/startupPrompts'
import * as submitStall from '../../lib/submitStall'
import * as submitTurnConfirm from '../../lib/submitTurnConfirm'
import * as claudeOptionList from '../../lib/claudeOptionList'
import * as terminalPaidMenu from '../../lib/terminalPaidMenu'
import { agentUsesBracketedPaste } from '../../platform/plugin-shell/agentProfile'
import { injectionChunks } from '../../platform/terminal/lib/cliContext'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const NAMES = ['injectText', 'flattenForInjection', 'paneShowsPermissionMenu', 'lowerCaseKeys', 'lowerCaseList', 'paidMenuOnScreen', 'menuMayCharge', 'menuAsksToPay', 'workspaceTrustShown', 'userDialogShown', 'switchAsksQuestion']
function functionSource(name: string): string {
  const start = appSource.search(new RegExp(`(?:async )?function ${name}\\(`))
  expect(start, `${name} should exist`).toBeGreaterThan(-1)
  return appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
}
const BOXES = appSource.slice(appSource.indexOf('const QUESTION_BOX: '), appSource.indexOf('/** An automatic reply is the user'))
const KNOWN_GLOBALS = new Set(['Promise', 'Date', 'Array', 'Map', 'Set', 'Object', 'String', 'Number', 'JSON', 'Error', 'console', 'Math', 'undefined', 'RegExp'])

const RULE = '─'.repeat(60)
const EMPTY = `⏺ Done.\n\n${RULE}\n❯ \n${RULE}\n  ? for shortcuts`
const choice = (rows: string[], question = 'Which size?'): string =>
  [RULE, ' ☐ Size', '', ` ${question}`, '', ...rows.map((row, i) => ` ${i ? ' ' : '❯'} ${i + 1}. ${row}`), '', ' Enter to select · ↑/↓ to navigate · Esc to cancel'].join('\n')
const PRICED = choice(['Stay on this plan', 'Pro, $20 a month', 'Type something.'])

/** Claude Code 2.1.329 in a pane of 100 columns, 2026-12-28: `cursor` is the row its cursor is on. */
const LIVE_RULE = '─'.repeat(100)
const live = (cursor: number, own = 'Type something.', keys = 'Enter to select · ↑/↓ to navigate · Esc to cancel'): string => {
  const row = (n: number, text: string): string => `${n === cursor ? '❯' : ' '} ${n}. ${text}`
  return ['', ' ▐▛███▛█   Claude Code v2.1.329', '▝▜██████▀  Sonnet 5.5 · API Usage Billing', ' ▝▝   ▝▝   /private/tmp/demo', '', '❯ 用選單問我', LIVE_RULE, ' ☐ 顏色 ', '', '今天的報告要用哪一種顏色？', '', row(1, '紅色'), '     用紅色', row(2, '藍色'), '     用藍色', row(3, own), LIVE_RULE, row(4, 'Chat about this'), '', keys, '', ''].join('\n')
}
const LIVE = live(1)
const took = (answer: string): string => live(3, `${answer} `, 'Enter to select · ↑/↓ to navigate · ctrl+g to edit in Vim · Esc to cancel')
/** As drawn, before the paste and after it: 100 columns on 2.1.329, 59 on 2.1.352. */
const SAMPLES = {
  '2.1.329': [['',
  ' ▐▛███▛█   Claude Code v2.1.329',
  '▝▜██████▀  Sonnet 5.5 · API Usage Billing',
  ' ▝▝   ▝▝   /private/tmp/demo',
  '',
  '',
  '❯ 用選單問我                                                                                        ',
  '────────────────────────────────────────────────────────────────────────────────────────────────────',
  ' ☐ 顏色 ',
  '',
  '今天的報告要用哪一種顏色？',
  '',
  '❯ 1. 紅色',
  '     用紅色',
  '  2. 藍色',
  '     用藍色',
  '  3. Type something.',
  '────────────────────────────────────────────────────────────────────────────────────────────────────',
  '  4. Chat about this',
  '',
  'Enter to select · ↑/↓ to navigate · Esc to cancel'].join('\n'), ['',
  ' ▐▛███▛█   Claude Code v2.1.329',
  '▝▜██████▀  Sonnet 5.5 · API Usage Billing',
  ' ▝▝   ▝▝   /private/tmp/demo',
  '',
  '',
  '❯ 用選單問我                                                                                        ',
  '────────────────────────────────────────────────────────────────────────────────────────────────────',
  ' ☐ 顏色 ',
  '',
  '今天的報告要用哪一種顏色？',
  '',
  '  1. 紅色',
  '     用紅色',
  '  2. 藍色',
  '     用藍色',
  '❯ 3. 藍色 ',
  '────────────────────────────────────────────────────────────────────────────────────────────────────',
  '  4. Chat about this',
  '',
  'Enter to select · ↑/↓ to navigate · ctrl+g to edit in Vim · Esc to cancel'].join('\n')],
  '2.1.352': [['',
  '  ',
  '  No result recorded for 1 call ',
  '  ⎿  $ touch phone-9.txt',
  '  ⎿  Interrupted · What should Claude do instead?',
  '',
  '❯ 請問我一題選擇題                                         ',
  '  ',
  '───────────────────────────────────────────────────────────',
  '  Ask · 顏色',
  '',
  '  你喜歡哪個顏色？',
  '  ❯ 1. 紅色                            ',
  '       暖色',
  '    2. 藍色',
  '       冷色',
  '    3. Type something else',
  '',
  '  ↑/↓ to navigate · enter to select · esc to cancel'].join('\n'), ['',
  '  ',
  '  No result recorded for 1 call ',
  '  ⎿  $ touch phone-9.txt',
  '  ⎿  Interrupted · What should Claude do instead?',
  '',
  '❯ 請問我一題選擇題                                         ',
  '  ',
  '───────────────────────────────────────────────────────────',
  '  Ask · 顏色',
  '',
  '  你喜歡哪個顏色？',
  '    1. 紅色                            ',
  '       暖色',
  '    2. 藍色',
  '       冷色',
  '  ❯ 3. 藍色 ',
  '',
  '  enter to submit · ctrl+g to edit in Vim · esc to cancel'].join('\n')],
}
/** The same list as 2.1.352 draws it. */
const newer = (screen: string): string => screen
  .replace(/^ ☐ (.*?) ?$/m, '  Ask · $1').replace('Type something.', 'Type something else').replace(/─+\n(?:❯| ) 4\. Chat about this\n/, '')
  .replace(/^Enter to select .*ctrl\+g.*$/m, '  enter to submit · ctrl+g to edit in Vim · esc to cancel').replace(/^Enter to select .*$/m, '  ↑/↓ to navigate · enter to select · esc to cancel')
const permission = (command: string): string =>
  [RULE, ' Bash command', '', `   ${command}`, '', ' Do you want to proceed?', ' ❯ 1. Yes', '   2. Yes, and always allow access to /work/app from this project', '   3. No', '', ' Esc to cancel · Tab to amend'].join('\n')
const PERMISSION = permission('touch notes.txt')
const EDIT = [RULE, ' Edit file', ' notes.txt', '', ' Do you want to make this edit to notes.txt?', ' ❯ 1. Yes', '   2. Yes, allow all edits during this session (shift+tab)', '   3. No, and tell Claude what to do differently (esc)', '', ' Esc to cancel · Tab to amend'].join('\n')
const lower = (screen: string): string => screen.replace(/^ ?(?:Enter|Esc|Tab) to .*$/gm, (keys) => keys.toLowerCase())
const CASES: [string, (screen: string) => string][] = [['capitals', (s) => s], ['lower case', lower], ['lower case, as 2.1.352 draws them', newer]]

/** One Claude pane. `onTyped` and `onEnter` say what its screen shows after. */
async function pane(opts: { screen: string; guard: boolean; settled?: boolean; onTyped?: string; onEnter?: string; held?: string; agentKey?: string; pastes?: boolean }) {
  let screen = opts.screen
  let bytes = 1_000
  const typed: string[] = []
  const ref = {
    sessionId: 's1', displayStatus: 'awaiting', awaitingKind: 'permission', cleanBuffer: '',
    awaitingHeld: () => (opts.held ? { since: 1, key: opts.held } : { since: 0, key: '' }),
    readScreenTail: (n: number) => screen.split('\n').slice(-n).join('\n'),
    readVisibleScreen: () => screen,
    terminalSize: () => ({ cols: 80, rows: 40 }),
    isBracketedPasteActive: () => opts.pastes ?? true,
  }
  const agentKey = opts.agentKey ?? 'claude'
  const scope: Record<string, unknown> = {
    ...accountMismatch, ...claudeLimitMenu, ...cliAwaitingInput, ...cliCoordination, ...injectChunkSend, ...injectEcho, ...paneAnswerKeys, ...resumeMenuAuto,
    ...sessionMarkerTurn, ...startupPrompts, ...submitStall, ...submitTurnConfirm, ...terminalPaidMenu, ...claudeOptionList,
    guardStore: { settled: { value: opts.settled ?? true }, enabled: { value: opts.guard } },
    backend: {
      send: async (type: string, payload: { data?: string }) => {
        if (type === 'terminal.input' && payload.data) {
          typed.push(payload.data)
          if (payload.data === '\r') screen = opts.onEnter ?? EMPTY
          else bytes += 30
        }
        return { ok: true, payload: { ok: true, pending: 0 } }
      },
    },
    paneRefs: { p1: ref },
    paidGuard: createPaidMenuGuard({ agentKey: () => agentKey, screens: () => [screen], onLeft: () => {} }),
    panes: { value: [{ id: 'p1', agentKey, realized: true }] },
    paneScreenAgentKey: (p: { agentKey: string } | undefined) => p?.agentKey,
    paneVisibleScreen: () => screen,
    AWAITING_SCREEN_LINES: 25,
    TERMINAL_AGENT_KEY: 'terminal',
    paneClearUpdatePrompt: async () => 'none',
    updatePromptOnScreen: () => false,
    clearLeftoverPrompt: async () => {},
    paneCleanBytes: () => bytes,
    agentUsesBracketedPaste,
    injectionChunks,
    inputBlocks: { get: () => null, onUnblocked: () => {} },
    needsInputWait: () => false,
    // The CLI painted after the text went in, none of which is the text.
    awaitEcho: async () => {
      screen = opts.onTyped ?? screen
      return { outcome: 'ready', echo: 'growth' }
    },
    echoTimeoutFor: () => 8_000,
    sleep: async (ms: number) => { vi.setSystemTime(Date.now() + ms) },
    paneTurnStartedAt: new Map(), paneTurnCompleteAt: new Map(), paneLastActiveAt: new Map(),
  }
  const proxy = new Proxy(scope, {
    has: (target, key) => typeof key === 'string' && (key in target || !KNOWN_GLOBALS.has(key)),
    get: (target, key) => (key === Symbol.unscopables ? undefined : key in target ? target[key as string] : vi.fn()),
  })
  const { code } = await transformWithEsbuild(`${BOXES}\n${NAMES.map(functionSource).join('\n')}\nreturn { injectText }`, 'AppAutoReplyEnter.ts', { loader: 'ts' })
  const { injectText } = new Function('scope', `with (scope) { return (function () {${code}})() }`)(proxy) as { injectText: (...args: unknown[]) => Promise<boolean> }
  return {
    send: (label = 'auto-answer:stage-01', text = 'Large, as it holds more') => injectText('s1', text, label),
    show: (next: string) => { screen = next },
    enters: () => typed.filter((d) => d === '\r').length,
    typed,
  }
}

describe.each(CASES)("an automatic reply, Claude's key hints in %s", (_name, drawn) => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(Date.UTC(2026, 11, 28, 4, 0, 0))
  })
  afterEach(() => vi.useRealTimers())

  describe.each(['auto-answer:stage-01', 'user-answer:stage-01'])('%s', (label) => {
    it.each(['藍色', '都可以', '請繼續'])('%s is submitted once from the row that took it', async (answer) => {
      // Full screen, and in the terminal's own scrollback, a row further up.
      for (const [guard, shown] of [[true, drawn], [false, drawn], [true, (s: string) => `${drawn(s)}\n`.slice(1)], [false, (s: string) => `${drawn(s)}\n`.slice(1)]] as const) {
        const p = await pane({ screen: shown(LIVE), guard, onTyped: shown(took(answer)) })
        expect(await p.send(label, answer)).toBe(true)
        expect(p.enters()).toBe(1)
        expect(p.typed.slice(0, -1).join('')).toBe(`\x1b[200~${answer}\x1b[201~`)
      }
    })

    it('is submitted under talk of money that is no part of the list', async () => {
      const above = '⏺ The plan costs $20 a month, and you have bought credits.\n'
      const p = await pane({ screen: above + drawn(LIVE), guard: true, onTyped: above + drawn(took('藍色')) })
      await p.send(label, '藍色')
      expect(p.enters()).toBe(1)
    })

    it('is submitted when a row of the list says the same', async () => {
      const p = await pane({ screen: drawn(LIVE), guard: true, onTyped: drawn(took('紅色')) })
      expect(await p.send(label, '紅色')).toBe(true)
      expect(p.enters()).toBe(1)
    })

    it('is submitted when the cursor was on that row already', async () => {
      const p = await pane({ screen: drawn(live(3)), guard: true, onTyped: drawn(took('藍色')) })
      expect(await p.send(label, '藍色')).toBe(true)
      expect(p.enters()).toBe(1)
    })

    it('goes into the input box under a list quoted above it', async () => {
      const quoted = `⏺ It showed:\n${LIVE}\n${EMPTY}`
      const p = await pane({ screen: quoted, guard: true, onTyped: quoted.replace(/❯ \n(─+)\n {2}\?/, '❯ 藍色\n$1\n  ?') })
      expect(await p.send(label, '藍色')).toBe(true)
      expect(p.enters()).toBe(1)
    })

    const NEXT = took('Yes').replace('哪一種顏色', '哪一種字型')
    it.each([
      ['the list did not change', '藍色', LIVE],
      ['its cursor was on a row that says the same', '紅色', LIVE],
      ['the row took a part of it', '藍色', took('藍')],
      ['the row took more than it', '藍色', took('藍色 深一點')],
      ['the row shows it folded up', '藍色', took('[Pasted text #1 +3 lines]')],
      ['it goes on in the row below', '藍色', took('藍色').replace('藍色 \n', '藍\n     色\n')],
      ['the cursor went to a row that says the same', '藍色', live(2)],
      ['it has a number of its own', '2. 藍色', took('藍色')],
      ['a permission box took the place of the list', 'Yes', PERMISSION],
      ['an edit to allow took the place of the list', 'Yes', EDIT],
      ['the folder to trust took the place of the list', 'Yes, I trust this folder', ' Accessing workspace:\n\n /work/app\n\n Quick safety check: Is this a project you created or one you trust?\n\n ❯ 1. Yes, I trust this folder\n   2. No, exit\n\n Enter to confirm · Esc to cancel'],
      ['the answers to send took the place of the list', 'Submit answers', `${LIVE_RULE}\n←  ☒ 顏色  ✔ Submit  →\n\nReady to submit your answers?\n\n❯ 1. Submit answers\n  2. Cancel`],
      ['the next question took the place of the list', 'Yes', NEXT],
      ['another row of the list changed', '藍色', took('藍色').replace('1. 紅色', '1. 綠色')],
      ['the list speaks of money by then', '藍色', took('藍色').replace('用紅色', '每月 $20')],
    ])('is not submitted when %s', async (_what, answer, after) => {
      for (const guard of [true, false]) {
        const p = await pane({ screen: drawn(LIVE), guard, onTyped: drawn(after) })
        expect(await p.send(label, answer)).toBe(false)
        expect(p.enters()).toBe(0)
      }
    })

    it.each([
      ['has words in the row for one\'s own', took('藍')],
      ['speaks of money', PRICED],
      ['has a row about paying', LIVE.replace('用紅色', '要付費 $20')],
      ['is one of several questions', LIVE.replace(' ☐ 顏色 ', '←  ☐ 顏色  ☐ 字型  ✔ Submit  →')],
      ['has rows to tick', LIVE.replace(/(\d)\. (紅色|藍色|Type)/g, '$1. [ ] $2')],
      ['has no row for one\'s own', LIVE.replace(/^.*Type something\.\n/m, '')],
      ['starts above the screen', LIVE.slice(LIVE.indexOf('今天'))],
    ])('is not typed into a list that %s', async (_what, screen) => {
      const p = await pane({ screen: drawn(screen), guard: false })
      expect(await p.send(label, '藍色')).toBe(false)
      expect(p.typed).toEqual([])
    })

    it('is not typed into a list by a CLI that takes no paste', async () => {
      const p = await pane({ screen: drawn(LIVE), guard: false, pastes: false })
      expect(await p.send(label, '藍色')).toBe(false)
      expect(p.typed).toEqual([])
    })

    it('presses no second Enter into a list that stays', async () => {
      const p = await pane({ screen: drawn(LIVE), guard: true, onTyped: drawn(took('藍色')), onEnter: drawn(took('藍色')) })
      expect(await p.send(label, '藍色')).toBe(true)
      expect(p.enters()).toBe(1)
      const next = await pane({ screen: drawn(LIVE), guard: false, onTyped: drawn(took('藍色')), onEnter: `⏺ Answered:\n  ⎿  → 藍色\n${PERMISSION}` })
      expect(await next.send(label, '藍色')).toBe(true)
      expect(next.enters()).toBe(1)
    })
  })

  it.each(['nudge:01', 'agent-msg', 'loop-start'])('%s is not submitted into it', async (label) => {
    const p = await pane({ screen: drawn(LIVE), guard: false, onTyped: drawn(took('請繼續')) })
    await p.send(label, '請繼續')
    expect(p.enters()).toBe(0)
  })

  it.each([['a command', PERMISSION], ['an edit', EDIT]])('an answer is not submitted into the permission box of %s', async (_what, screen) => {
    for (const label of ['auto-answer:stage-01', 'user-answer:stage-01']) {
      for (const guard of [true, false]) {
        const p = await pane({ screen: drawn(screen), guard })
        await p.send(label, 'Yes')
        expect(p.enters()).toBe(0)
      }
    }
  })
})

describe.each(Object.entries(SAMPLES))('an answer to the list as %s drew it', (_version, [list, taken]) => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(Date.UTC(2026, 11, 28, 4, 0, 0))
  })
  afterEach(() => vi.useRealTimers())

  const HOW = ['auto-answer:stage-01', 'user-answer:stage-01'].flatMap((label) => [true, false].flatMap((guard) => ['', 'AskUserQuestion'].map((held) => ({ label, guard, held }))))
  const fold = (screen: string): string => screen.replace(/ · ((?:ctrl\+g .* · )?[Ee]sc to cancel)/, ' ·\n  $1')
  const above = (screen: string): string => `⏺ The plan costs $20 a month, and you have bought credits.\n${screen}`
  const asks = (screen: string): string => screen.replace(/([色])？/, '$1？每月 $20')
  const row = (screen: string): string => screen.replace(/(用紅色|暖色)/, '付費 $20')

  it.each<[string, number, string, string, string]>([
    ['is submitted', 1, '藍色', list, taken],
    ['is submitted with the keys folded in a narrow pane', 1, '藍色', fold(list), fold(taken)],
    ['is submitted with money spoken of above it', 1, '藍色', above(list), above(taken)],
    ['is the user\'s when the question speaks of money', 0, '藍色', asks(list), asks(taken)],
    ['is the user\'s when a row speaks of money', 0, '藍色', row(list), row(taken)],
    ['is the user\'s when the list speaks of money by then', 0, '藍色', list, row(taken)],
    ['is the user\'s when a permission box took its place', 0, 'Yes', list, PERMISSION],
    ['is the user\'s when it was typed and not pasted', 0, '藍色', list, list],
    ['is the user\'s when an earlier answer is still in the row', 0, '藍色', taken, taken.replace('3. 藍色', '3. 藍色藍色')],
  ])('%s', async (_what, enters, answer, before, after) => {
    for (const { label, guard, held } of HOW) {
      const p = await pane({ screen: before, guard, held, onTyped: after })
      expect(await p.send(label, answer), JSON.stringify({ label, guard, held })).toBe(enters === 1)
      expect(p.enters()).toBe(enters)
    }
  })

  it('is not submitted when given again over an answer still in the row', async () => {
    for (const answer of ['藍色', '紅色']) {
      for (const guard of [true, false]) {
        // The first is put in and stopped at; the user then answers from the run's card.
        const p = await pane({ screen: list, guard, onTyped: row(taken) })
        expect(await p.send('auto-answer:stage-01', '藍色')).toBe(false)
        const typed = p.typed.length
        p.show(taken)
        expect(await p.send('user-answer:stage-01', answer)).toBe(false)
        expect(p.typed.length).toBe(typed)
        expect(p.enters()).toBe(0)
      }
    }
  })

  it('that speaks of money takes no other text either, before the paste or after it', async () => {
    for (const screen of [asks(list), row(list), asks(taken), row(taken)]) {
      for (const label of ['nudge:01', 'agent-msg', 'auto-answer:stage-01']) {
        const p = await pane({ screen, guard: false })
        await p.send(label, 'continue')
        expect(p.enters()).toBe(0)
      }
    }
  })
})
