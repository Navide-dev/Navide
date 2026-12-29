// @vitest-environment happy-dom
// Issue #973 (0.2.51, Linux, Codex 0.172.0): a pipeline kickoff of 2,706
// characters sat in Codex's box as "[Pasted Content 2706 chars]" while the log
// said "not injected — echo none, submit none, 0 Enter(s)", three times over.
//
// injectText is lifted out of App.vue and run on a fake clock against made-up
// Codex screens: the summary as the report shows it, wrapped in a narrow pane,
// in a box with no frame. The banner of a new session is the only frame.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { transformWithEsbuild } from 'vite'
import { composerClearKeys } from '../../lib/cliCoordination'
import * as injectChunkSend from '../../lib/injectChunkSend'
import * as injectEcho from '../../lib/injectEcho'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import { awaitEcho } from '../../lib/ptyInputBlock'
import * as submitStall from '../../lib/submitStall'
import * as submitTurnConfirm from '../../lib/submitTurnConfirm'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const start = appSource.indexOf('async function injectText(')
const source = appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
const KNOWN_GLOBALS = new Set(['Promise', 'Date', 'Array', 'Map', 'Set', 'Object', 'String', 'Number', 'JSON', 'Error', 'console', 'Math', 'undefined', 'RegExp'])

async function loadInjectText(scope: Record<string, unknown>) {
  const { code } = await transformWithEsbuild(`${source}\nreturn { injectText }`, 'AppCodexPaste.ts', { loader: 'ts' })
  const proxy = new Proxy(scope, {
    has: (target, key) => typeof key === 'string' && (key in target || !KNOWN_GLOBALS.has(key)),
    get: (target, key) => (key === Symbol.unscopables ? undefined : key in target ? target[key as string] : vi.fn()),
  })
  return new Function('scope', `with (scope) { return (function () {${code}})() }`)(proxy) as {
    injectText: (...args: unknown[]) => Promise<boolean>
  }
}

const TEXT = '[→ KICKOFF:STAGE-L1]\n' + 'one more line of the task\n'.repeat(103) + 'the end'
const BANNER = ['╭──────────────────────╮', '│ >_ OpenAI Codex      │', '╰──────────────────────╯', '']
const codex = (box: string, banner = true) => [...(banner ? BANNER : []), box, '', '  gpt-6.2-sol · 100% left'].join('\n')
const EMPTY = '› Ask Codex to do anything'
const SUMMARY = `› [Pasted Content ${TEXT.length}\n  chars]`
const PAID = 'You are out of credits. Buy more credits?\n› 1. Yes\n  2. No\n\n  Press enter to confirm'

const T0 = Date.UTC(2026, 11, 27, 4, 54, 29)

/** `takesEnter`: which Enter the CLI acts on, `sent`: the screen it draws then,
 *  `after`: the screen the paste leaves. `drawnIn`, `loggedIn`: how long after
 *  the Enter it took the window sees that screen, and the turn in the log. */
async function run(opts: { message?: boolean; takesEnter?: number; banner?: boolean; after?: string; sent?: string; drawnIn?: number; loggedIn?: number } = {}) {
  let screen = codex(EMPTY, opts.banner)
  let cleanBuffer = screen
  let bytes = 1_000
  let enters = 0
  const writes: string[] = []
  let late: { at: number; do: () => void }[] = []
  const then = (ms: number, act: () => void) => { if (ms) late.push({ at: Date.now() + ms, do: act }); else act() }
  const turnStartedAt = new Map<string, number>()
  const print = (text: string) => { cleanBuffer += text; bytes += text.length }
  const backend = {
    send: vi.fn(async (_type: string, { data }: { data?: string }) => {
      if (!data) return { ok: true, payload: { ok: true, pending: 0 } }
      writes.push(data)
      if (data === '\r') {
        if (++enters === (opts.takesEnter ?? 1)) {
          then(opts.drawnIn ?? 0, () => { screen = opts.sent ?? codex(EMPTY, opts.banner) })
          then(opts.loggedIn ?? 0, () => { turnStartedAt.set('p1', Date.now() + 1) })
        }
        print(' redrawn')
      } else if (data === TEXT) {
        screen = opts.after ?? codex(SUMMARY, opts.banner)
        print(SUMMARY)
      }
      return { ok: true, payload: { ok: true, pending: 0 } }
    }),
  }
  const ref = {
    sessionId: 's1',
    displayStatus: 'idle',
    get cleanBuffer() { return cleanBuffer },
    readScreenTail: (n: number) => screen.split('\n').slice(-n).join('\n'),
    readVisibleScreen: () => screen,
    terminalSize: () => ({ cols: 40, rows: 40 }),
    isBracketedPasteActive: () => true,
    awaitingKind: null,
  }
  const { injectText } = await loadInjectText({
    ...injectEcho, ...submitTurnConfirm, ...submitStall, ...injectChunkSend,
    awaitEcho, composerClearKeys, backend,
    paneRefs: { p1: ref },
    paidGuard: createPaidMenuGuard({ agentKey: () => 'codex', screens: () => [screen], onLeft: () => {} }),
    panes: { value: [{ id: 'p1', agentKey: 'codex' }] },
    paneCleanBytes: () => bytes,
    TERMINAL_AGENT_KEY: 'terminal',
    agentUsesBracketedPaste: () => true,
    paneMultilineRefusal: () => false,
    injectionChunks: (body: string) => [body],
    flattenForInjection: (t: string) => t,
    inputBlocks: { get: () => null, onUnblocked: () => {} },
    needsInputWait: () => false,
    injectFailedMessage: () => 'never echoed',
    recordDiagnostic: () => {},
    sleep: async (ms: number) => {
      vi.setSystemTime(Date.now() + ms)
      for (const due of late.filter((one) => one.at <= Date.now())) due.do()
      late = late.filter((one) => one.at > Date.now())
    },
    paneTurnStartedAt: turnStartedAt,
    paneTurnCompleteAt: new Map([['p1', T0 - 30_000]]),
    paneLastActiveAt: new Map([['p1', T0 - 60_000]]),
  })
  const evidence: { echo?: unknown; submit?: unknown; enters?: number; limitMenu?: boolean } = {}
  // A message (cli_send, a chat) waits for its pane; a kickoff does not.
  const ok = await injectText('s1', TEXT, opts.message ? 'message' : 'kickoff:L1', true, opts.message ? () => {} : undefined, evidence)
  return { ok, evidence, enters, pasted: writes.filter((w) => w === TEXT).length, writes }
}

describe('a long text Codex sums up as "[Pasted Content N chars]"', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(T0)
    vi.spyOn(console, 'error').mockImplementation(() => {})
    vi.spyOn(console, 'warn').mockImplementation(() => {})
  })
  afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers() })

  it.each([
    ['a kickoff', { }],
    ['a kickoff, the banner scrolled away', { banner: false }],
    ['a message', { message: true }],
  ])('%s is submitted: pasted once, one Enter', async (_name, opts) => {
    const r = await run(opts)
    expect(r).toMatchObject({ ok: true, pasted: 1, enters: 1, evidence: { echo: 'placeholder', submit: 'turn' } })
    expect(injectEcho.kickoffVerified(r.evidence.echo as never, r.evidence.submit as never, true)).toBe(true)
  })

  it.each([true, false])('an Enter that did not take is pressed again, not called sent (banner: %s)', async (banner) => {
    const r = await run({ takesEnter: 2, banner })
    expect(r).toMatchObject({ ok: true, pasted: 1, enters: 2, evidence: { submit: 'turn' } })
  })

  it.each([true, false])('sent and still shown as a summary above the empty box is not taken for unsent (banner: %s)', async (banner) => {
    const r = await run({ banner, sent: codex(`${SUMMARY}\n\n${EMPTY}`, banner) })
    expect(r).toMatchObject({ ok: true, pasted: 1, enters: 1, evidence: { submit: 'turn' } })
  })

  it('a screen that comes late gets no second Enter once the log shows the turn', async () => {
    const r = await run({ sent: codex(SUMMARY) })
    expect(r).toMatchObject({ ok: true, pasted: 1, enters: 1, evidence: { submit: 'turn' } })
  })

  it.each([1_000, 2_000])('the summary still in the box %i ms after an Enter that took: no second one, whatever comes up then', async (drawnIn) => {
    const ask = '  Would you like to run the following command?\n\n› 1. Yes, proceed (y)\n  2. No, and tell Codex what to do differently (esc)'
    for (const sent of [undefined, ask, PAID]) {
      const r = await run({ sent, drawnIn, loggedIn: 3_000 })
      expect(r).toMatchObject({ ok: true, pasted: 1, enters: 1 })
    }
  })

  it('no second Enter goes into an approval that came up, the summary still above it or not', async () => {
    const ask = '  Would you like to run the following command?\n\n› 1. Yes, proceed (y)\n  2. No, and tell Codex what to do differently (esc)'
    for (const sent of [ask, `${SUMMARY}\n\n${ask}`]) expect((await run({ sent })).enters).toBe(1)
  })

  it('one the box never lets go of is reported as not sent', async () => {
    const r = await run({ takesEnter: 99 })
    expect(r).toMatchObject({ ok: false, pasted: 1, enters: 3 })
  })

  it('no Enter goes into a menu that can charge, whatever came up with the summary', async () => {
    for (const after of [`${SUMMARY}\n\n${PAID}`, PAID]) {
      const r = await run({ after })
      expect(r.enters).toBe(0)
      expect(r.ok).toBe(false)
    }
  })
})
