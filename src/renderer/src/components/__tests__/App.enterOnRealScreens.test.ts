// App's guard on screens Claude Code 2.1.329 drew: full screen, its default, and classic.
// a: an empty box; b1: an outside caller's message; b2: another pane's; c: about 1,000
// characters; d1: one answered; d2: a second one put in; e1, e2: the model menu.
import { readFileSync, readdirSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { transformWithEsbuild } from 'vite'
import { ref, watch } from 'vue'
import { renderEnvelope } from '../../lib/agentMessaging'
import * as guards from '../../lib/paidMenuGuard'
import { screenShowsUserDialog } from '../../lib/claudeLimitMenu'
import * as menuReader from '../../lib/terminalPaidMenu'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const source = appSource.slice(appSource.indexOf('const paidGuard = createPaidMenuGuard({'), appSource.indexOf('\n})\n', appSource.indexOf('const paidGuard = createPaidMenuGuard({')) + 4)
const built = transformWithEsbuild(`${source}\nreturn paidGuard`, 'guard.ts', { loader: 'ts' })
const FIXTURES = join(__dirname, '../../lib/__tests__/fixtures/claude-2.1.329')
const samples = ['full', 'classic'].flatMap((mode) => [...new Set(readdirSync(join(FIXTURES, mode)).map((file) => file.split('-')[0]))].map((size) => [mode, size] as const))

async function paneOf(mode: string, size: string) {
  const state = { shown: '', scrolled: '' }
  const gate = { hold: null as string | null, keyAt: 0, relayedAt: 0, twinKeyAt: 0, twinRelayedAt: 0, phoneAt: 0, reattachedAt: 0, screenKnownAt: 0, twinReattachedAt: 0, link: 'connected', linkAt: 0 }
  const [cols, rows] = size.split('x').map(Number)
  const scope: Record<string, unknown> = {
    ...guards, ...menuReader, AWAITING_SCREEN_LINES: 25, richTurns: { turnsFor: () => [] }, messagingHoldKey: () => gate.hold, paneTurnStartedAt: new Map(),
    i18n: { global: { t: (key: string) => key } }, recordDiagnostic: vi.fn(), notifyRestore: { toast: vi.fn(), toasts: { value: [] }, dismissToast: vi.fn() },
    panes: { value: [{ id: 'p1', agentKey: 'claude' }] }, paneScreenAgentKey: (p?: { agentKey: string }) => p?.agentKey, paneVisibleScreen: () => state.shown,
    paneRefs: { p1: { sessionId: 's1', readScreenTail: (count: number) => (state.scrolled || state.shown).replace(/\n[\s─]*$/, '').split('\n').slice(-count).join('\n'), isAltBuffer: mode === 'full', terminalSize: () => ({ cols, rows }), get lastUserKeyAt() { return gate.keyAt }, get lastAnswerKeysAt() { return gate.relayedAt }, get reattachedAt() { return gate.reattachedAt }, get screenKnownAt() { return gate.screenKnownAt } },
      p2: { get lastUserKeyAt() { return gate.twinKeyAt }, get lastAnswerKeysAt() { return gate.twinRelayedAt }, get reattachedAt() { return gate.twinReattachedAt } } },
    panesOnCli: () => ['p1', 'p2'], relayedKeysAt: { get: (session: string) => (session === 's1' ? gate.phoneAt : undefined) },
    backend: { status: { get value() { return gate.link } } }, backendLink: { get changedAt() { return gate.linkAt } },
  }
  const guard = new Function(...Object.keys(scope), (await built).code)(...Object.values(scope)) as ReturnType<typeof guards.createPaidMenuGuard>
  const screen = (key: string): string => readFileSync(join(FIXTURES, mode, `${size}-${key}.txt`), 'utf8').replace(/\n$/, '')
  /** Typed on one screen, Enter asked for on another. */
  const sends = (text: string, before: string, after: string): boolean => {
    state.shown = before
    if (guard.typingIsTheirs('p1', true, text)) return false
    state.shown = after
    return !guard.enterIsTheirs('p1', text, before)
  }
  /** Whether it is typed at all with that on screen. */
  const types = (shown: string): boolean => {
    state.shown = shown
    return !guard.typingIsTheirs('p1', true, LONG)
  }
  /** Left in the box on `held`, then asked for again with `now` on screen: goes in by its Enter alone, or not at all. */
  const again = (text: string, before: string, held: string, now: string, over: Record<string, unknown> = {}, twice = false, scrolled = ''): boolean => {
    Object.assign(gate, { hold: null, keyAt: 0, relayedAt: 0, twinKeyAt: 0, twinRelayedAt: 0, phoneAt: 0, reattachedAt: 0, screenKnownAt: 0, twinReattachedAt: 0, link: 'connected', linkAt: 0 }, over)
    state.scrolled = ''
    state.shown = before
    guard.gone('p1')
    if (guard.typingIsTheirs('p1', true, text)) throw new Error('not typed in the first place')
    state.shown = held
    guard.leave('p1', text, before, 1_000)
    if (twice) guard.leave('p1', text, before, 9_000)
    state.shown = now
    state.scrolled = scrolled
    const queueWaits = guard.waits('p1')
    const goes = !guard.typingIsTheirs('p1', true, text) && guard.settled('p1', text) && !guard.enterIsTheirs('p1', text, before)
    return goes && !queueWaits
  }
  /** A window that has just taken the CLI back, with `now` on screen, is asked to type `text`: nothing is known of what is in the box. */
  const typesAnew = (text: string, now: string, over: Record<string, unknown> = {}, scrolled = ''): boolean => {
    Object.assign(gate, { hold: null, keyAt: 0, relayedAt: 0, twinKeyAt: 0, twinRelayedAt: 0, phoneAt: 0, reattachedAt: 500, screenKnownAt: 600, twinReattachedAt: 0, link: 'connected', linkAt: 0 }, over)
    guard.gone('p1')
    ;[state.shown, state.scrolled] = [now, scrolled]
    // Asked again and again, as its queue does.
    const answers = [0, 1, 2].map(() => !guard.typingIsTheirs('p1', true, text))
    expect(new Set(answers).size).toBe(1)
    return answers[0]
  }
  return { screen, sends, types, again, typesAnew, state }
}

const outside = (id: string): string => renderEnvelope('an external client', '最新暗號是什麼？', { noReplyRoute: true, correlationId: id })
const LONG = '把這個檔案的測試補上，並確認結果。\n'.repeat(60)

describe.each(samples)('%s screen, %s', (mode, size) => {
  it('sends what is in the box, a second one like the first too', async () => {
    const { screen, sends } = await paneOf(mode, size)
    const b1 = screen('b1')
    const id = /息\s*([0-9a-f\s]{8,}?)）/.exec(b1)![1].replace(/\s/g, '')
    expect(sends(outside(id), screen('a'), b1)).toBe(true)
    expect(sends(outside('22222222'), screen('d1'), screen('d2'))).toBe(true)
    expect(sends(LONG, screen('a'), screen('c'))).toBe(true)
  })

  it('sends a message of another pane, and nothing when the end in the box is not its own', async () => {
    const { screen, sends, state } = await paneOf(mode, size)
    const at = (id: string): string => renderEnvelope('demo/a', '最新暗號是什麼？', { correlationId: `00000000-0000-4000-8000-000000000000:mcp:1111aaaa${id}` })
    // Not full screen, the start of the box went over the top: it is read there, and without it nothing is sent.
    const rows = screen('b2').split('\n')
    const [cols, height] = size.split('x').map(Number)
    if (mode === 'classic' && rows.slice(-height).filter((row) => /^─{3}/.test(row)).length < 2) {
      expect(sends(at('2222bbbb'), screen('a'), screen('b2'))).toBe(false)
      const inside = rows.slice(0, rows.findIndex((row) => /^─{3}/.test(row))).join('').replace(/\s+/g, '')
      const start = at('2222bbbb').replace(/\s+/g, '').slice(0, -inside.length)
      expect(start.length).toBeGreaterThan(0)
      state.scrolled = `${'─'.repeat(cols)}\n❯ ${start}\n${screen('b2')}`
    }
    expect(sends(at('2222bbbb'), screen('a'), screen('b2'))).toBe(true)
    expect(sends(`${at('2222bbbb')} One more thing.`, screen('a'), screen('b2'))).toBe(false)
  })

  it('sends a long one that is one row in the box, with the one before it a row like it', async () => {
    const { screen, sends } = await paneOf(mode, size)
    // The one before it as its own row over the reply, with the same number.
    const over = '❯ [Pasted text #1 +2 lines]\n\n⏺ 收到\n'
    expect(sends(LONG, `${over}\n${screen('a')}`, `${over}\n${screen('c')}`)).toBe(true)
  })

  // The first Enter was held while the box was being drawn: a low pane shows the end of the text, under "↑ N more".
  it('sends one left in the box by its Enter alone, once it is quiet, also with only its end in view', async () => {
    const { screen, again } = await paneOf(mode, size)
    const drawing = screen('d2').split('\n').slice(0, -3).join('\n')
    expect(again(outside('22222222'), screen('d1'), drawing, screen('d2'))).toBe(true)
    expect(again(outside('22222222'), screen('d1'), screen('d2'), screen('d2'))).toBe(true)
  })

  it('leaves it there while a turn runs, with other words in the box, or once the user pressed a key', async () => {
    const { screen, again } = await paneOf(mode, size)
    const [text, before, now] = [outside('22222222'), screen('d1'), screen('d2')]
    const cut = /↑ \d+ more/.test(now)
    expect(again(text, before, now, now, { hold: 'mid-turn' })).toBe(false)
    expect(again(text, before, now, now.replace(/2+）/, (end) => `${end} 等等`))).toBe(false)
    expect(again(text, before, now, now.replace(/2+）/, '3333）'))).toBe(false)
    if (cut) {
      // From right before it was typed on, also when it was held a second time since.
      for (const twice of [false, true]) {
        // In its own terminal, relayed to it, and the same in the other pane on its CLI.
        for (const key of ['keyAt', 'relayedAt', 'twinKeyAt', 'twinRelayedAt', 'phoneAt', 'linkAt', 'reattachedAt', 'screenKnownAt', 'twinReattachedAt']) {
          expect(again(text, before, now, now, { [key]: 999 }, twice), key).toBe(true)
          expect(again(text, before, now, now, { [key]: 1_001 }, twice), key).toBe(false)
        }
        expect(again(text, before, now, now, { link: 'disconnected' }, twice)).toBe(false)
      }
      // Nothing says that rows are out of view.
      expect(again(text, before, now, now.replace(/↑ \d+ more/, '─'.repeat(8)))).toBe(false)
    }
    // Sent by the user: it is in the transcript, and the box is empty.
    expect(again(text, before, now, before.replaceAll('11111111', '22222222'))).toBe(false)
  })

  it('presses no Enter for one left there with a menu that can charge up, the first time or later', async () => {
    const { screen, sends, again } = await paneOf(mode, size)
    const [text, before, now] = [outside('22222222'), screen('d1'), screen('d2')]
    const rows = now.split('\n')
    const top = rows.findLastIndex((row, at) => /^─{3}/.test(row) && rows.slice(at + 1).some((below) => /^─{3}/.test(below)))
    const menus = [
      ['Turn on extra usage?', '❯ 1. Yes', '  2. No'], ['Turn on extra usage?', '● Yes', '○ No'], ['Usage limit reached', '  Upgrade now', '  Maybe later'],
      ["You've hit your session limit", 'What do you want to do?', '❯ 1. Stop and wait for limit to reset', '  2. Switch to usage credits', '', 'Enter to confirm · Esc to cancel'],
    ]
    for (const menu of menus) {
      const screens = [menu.join('\n'), `${now}\n${menu.join('\n')}`, ...(top < 0 ? [] : [[...rows.slice(0, top), ...menu, '', ...rows.slice(top)].join('\n')])]
      for (const up of screens) {
        expect(sends(text, before, up), `first: ${up}`).toBe(false)
        expect(again(text, before, now, up), `later: ${up}`).toBe(false)
        expect(again(text, before, up, up), `there all along: ${up}`).toBe(false)
      }
    }
  })

  it('waits for the user while the model menu is up, as long as its keys are in sight', async () => {
    const { screen, types } = await paneOf(mode, size)
    expect([screen('a'), screen('e1')].map(screenShowsUserDialog)).toEqual([false, true])
    expect(types(screen('a'))).toBe(true)
    expect(types(`${screen('e1')}\nDraws from extra usage\nEnter to save · Esc to cancel`)).toBe(false)
  })

  it('presses no Enter into the menu that takes the place of the box', async () => {
    const { screen, sends } = await paneOf(mode, size)
    for (const key of ['e1', 'e2']) {
      for (const menu of [screen(key), screen(key).replace(/Efficient for/, 'Draws from extra usage')]) expect(sends(outside('22222222'), screen('d1'), menu), key).toBe(false)
    }
  })
})

// The pane it was seen in, 56 columns by 14 rows: a one-line message of an outside caller, one row less once "1 waiting" is over it.
it('sends the one-line message of an outside caller left in a pane of 56 by 14', async () => {
  const { again } = await paneOf('full', '56x14')
  const rule = '─'.repeat(56)
  const over = ['❯ 記住暗號 sxa2-起點。只回收到。', '', '⏺ 收到', '', '✻ Baked for 4s · done 6:37 PM', '']
  const foot = [rule, '  ⏵⏵ bypass permissions on (shift+tab to cycle)']
  const before = [' ▐▛███▛█   Claude Code v2.1.329', '▝▜██████▀  Opus 5.5 · Claude Max', ' ▝▝   ▝▝   ~/wh/wm', '', ...over, rule, '❯ ', ...foot].join('\n')
  const text = renderEnvelope('an external client', '最新的暗號是什麼？只回暗號本身，不要加其他的字喔。', { noReplyRoute: true, correlationId: 'ed9acaff' })
  const now = [...over, `─── ↑ 2 more ${'─'.repeat(43)}`, '  （呼叫方沒有回信管道，不要用 MSG', '  區塊回覆：直接把回覆輸出在這個回合的最後；呼叫方會讀', '  取你的最後輸出；訊息 ed9acaff） ', ...foot].join('\n')
  expect(again(text, before, before, now)).toBe(true)
  expect(again(text, before, now, now)).toBe(true)
  expect(again(text, before, now, now, { hold: 'mid-turn' })).toBe(false)
  expect(again(text, before, now, now.replace('ed9acaff', 'ed9acaf0'))).toBe(false)
  for (const menu of ['Turn on extra usage?\n❯ 1. Yes\n  2. No', 'Usage limit reached\n  Upgrade now\n  Maybe later']) {
    for (const up of [`${now}\n${menu}`, now.replace('─── ↑', () => `${menu}\n\n─── ↑`), `${over.join('\n')}\n${menu}`]) {
      expect(again(text, before, now, up), up).toBe(false)
      expect(again(text, before, up, up), up).toBe(false)
    }
  }
})

const MENUS = [
  ['Turn on extra usage?', '❯ 1. Yes', '  2. No'], ['Turn on extra usage?', '● Yes', '○ No'], ['Usage limit reached', '  Upgrade now', '  Maybe later'],
  ["You've hit your session limit", 'What do you want to do?', '❯ 1. Stop and wait for limit to reset', '  2. Switch to usage credits', '', 'Enter to confirm · Esc to cancel'],
]
const LINE = '─'.repeat(56)
const UNDER = [LINE, '  ⏵⏵ bypass permissions on (shift+tab to cycle)']
const OVER = ['⏺ 收到', '', '✻ Baked for 4s · done 6:37 PM', '']
const EMPTY = [...OVER, LINE, '❯ ', ...UNDER].join('\n')

/** Every way a menu can be up around a box of which `inside` are the rows: over it, under it, in its place. */
const withMenu = (menu: string[], inside: string[]): string[][] => [
  [...OVER, ...menu, '', LINE, ...inside, ...UNDER], [...OVER, ...menu, LINE, ...inside, ...UNDER], [...OVER, LINE, ...inside, ...UNDER, ...menu],
  [...OVER, LINE, ...inside, LINE, ...menu], [...OVER, LINE, ...inside, LINE, '', ...menu], [...OVER, ...menu],
]

it.each<[string, string, string[]]>([
  ['the words', '把這個檔案的測試補上，並確認結果，做完以後回報給我。第二句也要看完。', ['❯ 把這個檔案的測試補上，並確認結果，', '  做完以後回報給我。第二句也要看完。']],
  ['a summary', LONG, ['❯ [Pasted text #1 +59 lines]']],
])('sends one left in a box whose start went over the top, with %s in it, and none with a menu that can charge', async (_name, text, inside) => {
  const { sends, again, state } = await paneOf('classic', '56x12')
  const all = [...OVER, LINE, ...inside, ...UNDER]
  // Only what is under the first row is in view; the rest is read further up.
  const view = (rows: string[], from: number): string => rows.slice(from).join('\n')
  const start = OVER.length + 2
  expect(again(text, EMPTY, EMPTY, view(all, start), {}, false, all.join('\n'))).toBe(true)
  for (const over of [{ hold: 'mid-turn' }, { keyAt: 1_001 }, { relayedAt: 1_001 }, { phoneAt: 1_001 }, { twinKeyAt: 1_001 }, { reattachedAt: 1_001 }]) {
    expect(again(text, EMPTY, EMPTY, view(all, start), over, false, all.join('\n')), JSON.stringify(over)).toBe(false)
  }
  for (const menu of MENUS) {
    // The box we typed into is up there, the menu is what is on screen.
    const gone = [[...all, ...menu], [...all, '', ...menu], [...OVER, LINE, ...inside, '', ...menu], [...OVER, LINE, ...inside, LINE, ...menu]]
      .map((rows) => [view(rows, rows.length - menu.length), rows.join('\n')])
    const around = withMenu(menu, inside).map((rows) => [view(rows, Math.max(rows.indexOf(inside[0]) + 1, rows.length - 12)), rows.join('\n')])
    for (const [shown, scrolled] of [...gone, ...around]) {
      expect(again(text, EMPTY, EMPTY, shown, {}, false, scrolled), scrolled).toBe(false)
      expect(again(text, EMPTY, shown, shown, {}, false, scrolled), scrolled).toBe(false)
      state.scrolled = scrolled
      expect(sends(text, EMPTY, shown), scrolled).toBe(false)
    }
  }
})

it('sees a box whose start went over the top with nothing under it, its lower rule left out of what is read further up', async () => {
  const { typesAnew } = await paneOf('classic', '56x12')
  const all = [...OVER, LINE, '❯ 把這個檔案的測試補上，', '  做完以後回報給我。', LINE]
  expect(typesAnew(LONG, all.slice(-2).join('\n'), {}, all.join('\n'))).toBe(false)
})

it.each(['full', 'classic'])('sends one with a line that starts with the mark of the box, and none with a menu that can charge or other words, %s', async (mode) => {
  const { sends, again } = await paneOf(mode, '56x20')
  const text = '請照下面這段做，做完以後回報結果給我：\n❯ 把測試補上\n最後再跑一次型別檢查，確認都過了。'
  const inside = ['❯ 請照下面這段做，做完以後回報結果給我：', '  ❯ 把測試補上', '  最後再跑一次型別檢查，確認都過了。']
  const drawn = (rows: string[]): string => [...OVER, LINE, ...rows, ...UNDER].join('\n')
  expect(again(text, EMPTY, EMPTY, drawn(inside))).toBe(true)
  expect(again(text, EMPTY, EMPTY, drawn(['❯ 請照下面這段做，做完以後不用回報給我：', ...inside.slice(1)]))).toBe(false)
  expect(again(text, EMPTY, EMPTY, drawn(inside.slice(1)))).toBe(false)
  expect(again(text, EMPTY, EMPTY, drawn(inside), { keyAt: 1_001 })).toBe(false)
  for (const menu of MENUS) {
    for (const rows of withMenu(menu, inside)) {
      const up = rows.join('\n')
      expect(again(text, EMPTY, EMPTY, up), up).toBe(false)
      expect(again(text, EMPTY, up, up), up).toBe(false)
      expect(sends(text, EMPTY, up), up).toBe(false)
    }
  }
})

it("counts a phone's keys, which the backend writes itself, from its event", () => {
  const start = appSource.indexOf("backend.on('terminal.input_relayed'")
  const on = vi.fn()
  const relayedKeysAt = new Map<string, number>()
  new Function('backend', 'relayedKeysAt', appSource.slice(start, appSource.indexOf('\n})\n', start) + 4).replace(' as { session_id?: string }', ''))({ on }, relayedKeysAt)
  on.mock.calls[0][1]({ session_id: 's1' })
  expect(relayedKeysAt.get('s1')).toBeGreaterThan(Date.now() - 1_000)
})

it('counts from a change of the link to the backend, as an event of it can be lost', async () => {
  const start = appSource.indexOf('const backendLink = ')
  const backend = { status: ref('connected') }
  const link = new Function('watch', 'backend', `${appSource.slice(start, appSource.indexOf('\n\n', start))}\nreturn backendLink`)(watch, backend) as { changedAt: number }
  expect(link.changedAt).toBe(0)
  backend.status.value = 'disconnected'
  expect(link.changedAt).toBeGreaterThan(0)
})

// The window was loaded again and took the running CLI back, and a message came after that.
describe.each(samples.filter(([mode]) => mode === 'full'))('a pane taken back before the message, %s screen, %s', (mode, size) => {
  const back = { reattachedAt: 500, screenKnownAt: 600, linkAt: 500, twinReattachedAt: 500 }
  const [text] = [outside('22222222')]

  it('sends the one left in its box, by its Enter alone', async () => {
    const { screen, again } = await paneOf(mode, size)
    expect(again(text, screen('d1'), screen('d1'), screen('d2'), back)).toBe(true)
  })

  it('sends none while a menu that can charge is up', async () => {
    const { screen, again } = await paneOf(mode, size)
    const rows = screen('d2').split('\n')
    const top = rows.findLastIndex((row, at) => /^─{3}/.test(row) && rows.slice(at + 1).some((below) => /^─{3}/.test(below)))
    for (const menu of MENUS.slice(0, 3)) {
      for (const up of [menu.join('\n'), [...rows, ...menu].join('\n'), [...rows.slice(0, top), ...menu, '', ...rows.slice(top)].join('\n')]) expect(again(text, screen('d1'), screen('d1'), up, back), up).toBe(false)
    }
  })

  it('sends none while the menu of a used up quota is up', async () => {
    const { screen, again } = await paneOf(mode, size)
    const rows = screen('d2').split('\n')
    const top = rows.findLastIndex((row, at) => /^─{3}/.test(row) && rows.slice(at + 1).some((below) => /^─{3}/.test(below)))
    const menu = MENUS[3]
    for (const up of [menu.join('\n'), [...rows, ...menu].join('\n'), [...rows.slice(0, top), ...menu, '', ...rows.slice(top)].join('\n')]) expect(again(text, screen('d1'), screen('d1'), up, back), up).toBe(false)
  })

  it('sends none with one character changed by the user, in view or out of it', async () => {
    const { screen, again } = await paneOf(mode, size)
    expect(again(text, screen('d1'), screen('d1'), screen('d2').replace(/2(\s*）)/, '3$1'), back)).toBe(false)
    // Out of view nothing on screen tells: the key does.
    if (/↑ \d+ more/.test(screen('d2'))) expect(again(text, screen('d1'), screen('d1'), screen('d2'), { ...back, keyAt: 1_001 })).toBe(false)
  })

  it('sends none of what the user typed there', async () => {
    const { screen, again } = await paneOf(mode, size)
    const own = screen('d1').replace(/^❯\s*$/m, '❯ 幫我看一下昨天的紀錄')
    expect(own).not.toBe(screen('d1'))
    for (const over of [back, { ...back, keyAt: 1_001 }, { ...back, hold: 'typing' }]) expect(again(text, screen('d1'), screen('d1'), own, over)).toBe(false)
  })

  it('sends none that went in while its old screen was up, as the box can hold words of the user before it', async () => {
    const { screen, again } = await paneOf(mode, size)
    if (!/↑ \d+ more/.test(screen('d2'))) return
    for (const screenKnownAt of [Infinity, 1_001]) expect(again(text, screen('d1'), screen('d1'), screen('d2'), { ...back, screenKnownAt })).toBe(false)
  })

  it('sends none that went in while no empty box was in view', async () => {
    const { screen, again } = await paneOf(mode, size)
    if (!/↑ \d+ more/.test(screen('d2'))) return
    for (const before of ['', '⏺ 好的']) expect(again(text, before, screen('d1'), screen('d2'), back)).toBe(false)
    // Without having been taken back, what was in the box is known.
    expect(again(text, screen('d1'), screen('d1'), screen('d2'), {})).toBe(true)
  })

  it('types nothing behind a text whose last line is an empty one', async () => {
    const { screen, typesAnew } = await paneOf(mode, size)
    const rows = screen('d2').trimEnd().split('\n')
    if (!/↑ \d+ more/.test(screen('d2'))) return
    const under = rows.findLastIndex((row) => /^─{3}/.test(row))
    rows[under - 1] = ' '
    expect(typesAnew(text, rows.join('\n'))).toBe(false)
  })

  it('types nothing behind a text that was in the box before, ours or not, when its start is out of view', async () => {
    const { screen, typesAnew } = await paneOf(mode, size)
    const now = screen('d2')
    // In view as a whole it is read elsewhere (messagingHoldKey), and holds nothing here.
    if (!/↑ \d+ more/.test(now)) return expect(typesAnew(text, now)).toBe(true)
    for (const shown of [now, now.replace(/2(\s*）)/, '3$1')]) expect(typesAnew(text, shown)).toBe(false)
    // An empty box takes it, and so does a pane this window started itself.
    expect(typesAnew(text, screen('d1'))).toBe(true)
    expect(typesAnew(text, now, { reattachedAt: 0 })).toBe(true)
  })

  it('sends none when it was taken back only after the message was typed, or a turn runs', async () => {
    const { screen, again } = await paneOf(mode, size)
    // A box in view as a whole is told by its words alone.
    const later = /↑ \d+ more/.test(screen('d2')) ? [{ ...back, reattachedAt: 1_001 }, { ...back, twinReattachedAt: 1_001 }, { ...back, linkAt: 1_001 }] : []
    for (const over of [...later, { ...back, hold: 'mid-turn' }]) {
      expect(again(text, screen('d1'), screen('d1'), screen('d2'), over)).toBe(false)
    }
  })
})

const read = (path: string): string => readFileSync(join(FIXTURES, '..', path), 'utf8').replace(/\n$/, '')

// 57 columns by 20 rows, a reply about credits that came in while the text went into the box.
it.each([1, 2, 3])('sends a text under a reply about credits that came up with it, sample %i', async (at) => {
  const { sends, state } = await paneOf('classic', '57x20')
  state.scrolled = read(`claude-about-credits/${at}-after-scrolled.txt`)
  const sent = read(`claude-about-credits/${at}-sent.txt`)
  expect(sends(sent, read(`claude-about-credits/${at}-before.txt`), read(`claude-about-credits/${at}-after.txt`))).toBe(true)
  // Other words than those in the box; a summary shows none.
  if (at === 1) expect(sends(`${sent} One more thing.`, read('claude-about-credits/1-before.txt'), read('claude-about-credits/1-after.txt'))).toBe(false)
})

it('reads the box of Claude Code 2.1.352 the same', async () => {
  const { sends } = await paneOf('classic', '59x19')
  const screen = (key: string): string => read(`claude-2.1.352/59x19-${key}.txt`)
  const long = Array.from({ length: 13 }, (_, at) => `第${at + 1}句：這是一段貼上用的測試文字，內容沒有意義，只用來看輸入框裝進很多字時的樣子。`).join('')
  expect(sends(long, screen('empty'), screen('long'))).toBe(true)
  expect(sends('藍色', screen('empty'), screen('short'))).toBe(true)
  for (const text of ['藍色', '紅色', '1', '3', long]) {
    for (const question of ['question', 'question-pasted']) expect(sends(text, screen('empty'), screen(question)), `${text} ${question}`).toBe(false)
  }
})

// The prompt before it is right over the rule of the menu it asked for: no box, though the words are the same.
it.each(['full', 'classic'])('takes no prompt in the transcript for the box: a question up, %s', async (mode) => {
  const { sends } = await paneOf(mode, '100x30')
  const question = read(`claude-question/${mode}.txt`)
  const said = question.split('\n').findLast((row) => /^❯ (?!\d)/.test(row))!.slice(2).trim()
  const empty = read('claude-2.1.339/100x30-empty.txt')
  for (const text of [said, '1', '3', '藍色', '紅色']) for (const screen of [question, read(`claude-question/${mode}-pasted.txt`)]) expect(sends(text, empty, screen), text).toBe(false)
})

// 550 characters in one line are not summed up: a low pane shows the end of them, under a rule that says so.
it.each(['57x20', '100x30', '106x40'])('reads the box of Claude Code 2.1.339 the same, %s', async (size) => {
  const { sends } = await paneOf('full', size)
  const screen = (key: string): string => read(`claude-2.1.339/${size}-${key}.txt`)
  const rows = screen('long').split('\n')
  const rules = rows.flatMap((row, at) => (/^─{3}/.test(row) ? [at] : []))
  const end = rows.slice(rules.length > 1 ? rules.at(-2)! + 1 : 0, rules.at(-1)).join('').replace(/^\s*❯/, '').replace(/\s+/g, '')
  expect(end.length).toBeGreaterThan(100)
  const typed = rules.length > 1 && !rows[rules.at(-2)!].includes('↑') ? end : `這段開頭看不到。${end}`
  expect(sends(typed, screen('empty'), screen('long'))).toBe(true)
  expect(sends(`${typed}再加一句。`, screen('empty'), screen('long'))).toBe(false)
  expect(sends(`${typed.slice(0, -40)}不同${typed.slice(-38)}`, screen('empty'), screen('long'))).toBe(false)
  expect(sends(renderEnvelope('demo/a', LONG, { correlationId: 'k:mcp:1111aaaa3333cccc' }), screen('empty'), screen('message'))).toBe(true)
  for (const text of ['1', 'Yes', '可以']) for (const key of ['empty', 'long']) expect(sends(text, screen('empty'), screen(key)), `${text} ${key}`).toBe(false)
})

// A command typed whole has Claude's list under the box, or over it full screen, its cursor on that command.
it.each(['full 57x20', 'full 106x40', 'classic 57x20', 'classic 106x40'])('sends a command with its list open, %s', async (pane) => {
  const [mode, size] = pane.split(' ')
  const { sends } = await paneOf(mode, size)
  const screen = (key: string): string => read(`claude-slash/${mode}-${size}-${key}.txt`)
  const empty = screen('at').replace(/^❯\s.*$/m, '❯ ')
  expect(sends('/compact', empty, screen('compact'))).toBe(true)
  expect(sends('/model', empty, screen('compact').replaceAll('/compact ', '/model   ').replace('Free up context by', 'Set the AI model'))).toBe(true)
  expect(sends('/mcp reconnect navide', empty, screen('mcp'))).toBe(true)
  expect(sends('請看 @README 這個檔', empty, screen('at'))).toBe(true)
  // Its cursor on another one, or one that is about paying.
  expect(sends('/compact', empty, screen('compact').replace(/^ {2}❯ \/compact/m, '  ❯ /upgrade'))).toBe(false)
  expect(sends('/upgrade', empty, screen('compact').replaceAll('/compact', '/upgrade').replace('Free up context by', 'Upgrade to Max for'))).toBe(false)
  expect(sends('/compact', empty, screen('compact').replace('Free up context by', 'Buy more credits'))).toBe(false)
})

it('sends a long text in a pane where the hint under it is folded in two, 24x12', async () => {
  const { sends } = await paneOf('classic', '24x12')
  const screen = (key: string): string => read(`claude-2.1.329/classic-24x12-${key}.txt`)
  expect(screen('c')).toMatch(/paste again to\s*\n\s*expand/)
  expect(sends(LONG, screen('a'), screen('c'))).toBe(true)
})

// The two places that press Enter again on a first task give no screen from before it: all on this one counts as new,
// and the banner of an account that pays by use says so.
it.each(['classic 57x20', 'full 57x20', 'classic 106x40'])('sends a short first task under the banner, pressed again: %s', async (pane) => {
  const [mode, size] = pane.split(' ')
  const { sends } = await paneOf(mode, size)
  const shown = read(`claude-slash/${mode}-${size}-mcp.txt`)
  expect(shown).toContain('API Usage Billing')
  expect(sends('/mcp reconnect navide', '', shown)).toBe(true)
  expect(sends('/mcp reconnect navide', '', shown.replace(/^(─{9,}\n❯\s\/mcp)/m, 'Buy more credits?\n$1'))).toBe(false)
})

it('sends a short first task under the banner of a narrow pane, pressed again', async () => {
  const { sends } = await paneOf('classic', '24x12')
  const empty = read('claude-2.1.329/classic-24x12-a.txt')
  expect(empty).toMatch(/Billing/)
  expect(sends('look at the batch', '', empty.replace(/^❯\s.*$/m, '❯ look at the batch'))).toBe(true)
})
