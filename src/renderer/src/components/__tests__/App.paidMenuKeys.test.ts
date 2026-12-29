// @vitest-environment happy-dom
// A menu with a row that costs money can come up between any two keys Navide
// presses. Each key asks again: none goes into the menu, Enter or not.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { isPaidCommand } from '../../lib/paidOption'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import { endsOnPaidMenu } from '../../lib/terminalPaidMenu'
import { AGENT_SPECS } from '../../platform/plugin-shell/agents'
import { transformWithEsbuild } from 'vite'
import { quotaHoldsMessages, screenShowsLimitMenu } from '../../lib/claudeLimitMenu'
import { composerClearKeys } from '../../lib/cliCoordination'
import * as injectChunkSend from '../../lib/injectChunkSend'
import * as injectEcho from '../../lib/injectEcho'
import { onModelPicker, onModelSwitchConfirm } from '../../lib/paneAnswerKeys'
import { renderEnvelope } from '../../lib/agentMessaging'
import { NOTICE_SENDER } from '../../composables/useAgentMessaging'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function functionSource(name: string): string {
  const start = appSource.search(new RegExp(`(?:async )?function ${name}\\(`))
  expect(start, `${name} should exist`).toBeGreaterThan(-1)
  return appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
}

const KNOWN_GLOBALS = new Set(['Promise', 'Date', 'Array', 'Map', 'Set', 'Object', 'String', 'Number', 'JSON', 'Error', 'console', 'Math', 'undefined', 'RegExp'])

async function lift<T>(body: string, scope: Record<string, unknown>): Promise<T> {
  const { code } = await transformWithEsbuild(body, 'AppPaidMenuKeys.ts', { loader: 'ts' })
  const proxy = new Proxy(scope, {
    has: (target, key) => typeof key === 'string' && (key in target || !KNOWN_GLOBALS.has(key)),
    get: (target, key) => (key === Symbol.unscopables ? undefined : key in target ? target[key as string] : vi.fn()),
  })
  return new Function('scope', `with (scope) { return (function () {${code}})() }`)(proxy) as T
}

const TEXT = Array.from({ length: 70 }, (_, i) => `kickoff line ${i}: do the stage work and report back`).join('\n')
const rule = '─'.repeat(60)
const box = (inside: string): string => `older output\n${rule}\n> ${inside}\n${rule}\n  ? for shortcuts`
const HELD = box(TEXT.split('\n').join('\n  '))
const PAID = ['Quota limit reached', '', '> Upgrade to AI Ultra', '  Add AI credits', '  Not now', '',
  'Keyboard: ↑/↓ Navigate  enter Select  esc Close', '', '    auto · Gemini Neon · high'].join('\n')

/** A pane whose screen is `held` until `menuAfter` keys went in, the menu from then on. */
function pane(menuAfter: number, held = HELD) {
  const keys: string[] = []
  const screen = (): string => (keys.length >= menuAfter ? PAID : held)
  const scope = {
    ...injectEcho,
    composerClearKeys,
    quotaHoldsMessages,
    panes: { value: [{ id: 'p1', agentKey: 'antigravity' }] },
    paneRefs: { p1: { sessionId: 's1', readVisibleScreen: screen, readScreenTail: screen, terminalSize: () => ({ cols: 80, rows: 30 }) } },
    paneScreenAgentKey: (p: { agentKey: string } | undefined) => p?.agentKey,
    paneVisibleScreen: screen,
    paidGuard: createPaidMenuGuard({ agentKey: () => 'claude', screens: () => [screen()], onLeft: () => {} }),
    paneAlive: () => true,
    updatePromptOnScreen: () => false,
    sleep: async (ms: number) => { vi.setSystemTime(Date.now() + ms) },
    backend: { send: async (_type: string, payload: { data: string }) => { keys.push(payload.data); return { ok: true } } },
  }
  return { keys, scope }
}

type HeldCopy = { pressEnter: () => Promise<boolean> }
/** Hands back what the code gives submitHeldCopy, to press its Enter by hand. */
const handOver = { submitHeldCopy: (deps: HeldCopy) => deps }

describe('no key goes into a menu that can spend money', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(Date.UTC(2026, 11, 26, 12, 0, 0))
  })
  afterEach(() => vi.useRealTimers())

  const check = functionSource('paidMenuOnScreen')

  async function openingTask(menuAfter: number, held?: string) {
    const body = functionSource('kickoffRequestedPane')
    const from = body.indexOf('resubmit: () => submitHeldCopy({')
    const resubmit = body.slice(from, body.indexOf('\n      }),\n', from) + '\n      }),'.length)
    const p = pane(menuAfter, held)
    const { resubmit: ask } = await lift<{ resubmit: () => HeldCopy }>(
      `${check}\nconst paneId = 'p1'\nreturn { ${resubmit} }`, { ...p.scope, ...handOver, text: TEXT, tail: '', screenTail: () => '' })
    return { keys: p.keys, press: ask().pressEnter }
  }

  it("the opening task's second Enter", async () => {
    const up = await openingTask(0)
    expect([await up.press(), up.keys]).toEqual([false, []])
    const later = await openingTask(1)
    expect([await later.press(), await later.press(), later.keys]).toEqual([true, false, ['\r']])
  })

  it('any key, when a short pane shows only the end of the menu', async () => {
    const seen = PAID.split('\n').slice(-5).join('\n')
    expect(quotaHoldsMessages({ agentKey: 'antigravity', screen: seen })).toBe(false)
    const p = pane(0)
    const { paidMenuOnScreen } = await lift<{ paidMenuOnScreen: (paneId: string) => boolean }>(
      `${check}\nreturn { paidMenuOnScreen }`, { ...p.scope, AWAITING_SCREEN_LINES: 25, paneVisibleScreen: () => seen })
    expect(paidMenuOnScreen('p1')).toBe(true)
    // A tall one shows all of it: what is above has gone by.
    const tall = await lift<{ paidMenuOnScreen: (paneId: string) => boolean }>(
      `${check}\nreturn { paidMenuOnScreen }`, { ...p.scope, AWAITING_SCREEN_LINES: 25, paneVisibleScreen: () => '\n'.repeat(30) })
    expect(tall.paidMenuOnScreen('p1')).toBe(false)
  })

  it('neither second Enter goes in on a screen that does not show the text in the box', async () => {
    for (const held of [box(''), 'Turn on extra usage?\n\n❯ Yes\n\n  No']) {
      for (const copy of [await openingTask(Infinity, held), await runsCopy(Infinity, true, held)]) {
        expect([await copy.press(), copy.keys], held).toEqual([false, []])
      }
    }
  })

  it('the queue waits while a text is left to the user', async () => {
    const holds = async (waits: boolean): Promise<string | null> => {
      const { deliveryHoldKey } = await lift<{ deliveryHoldKey: (paneId: string) => string | null }>(
        `${functionSource('deliveryHoldKey')}\nreturn { deliveryHoldKey }`,
        { panes: { value: [{ id: 'p1' }] }, messagingHoldKey: () => null, switchPendingHolds: new Map(), paidGuard: { waits: (id: string) => id === 'p1' && waits } })
      return deliveryHoldKey('p1')
    }
    expect(await holds(true)).toBe('paid-menu')
    expect(await holds(false)).toBeNull()
  })

  it('the Esc that stops the other panes of a failed run', async () => {
    for (const [menuAfter, sent] of [[0, []], [Infinity, ['\x1b']]] as const) {
      const p = pane(menuAfter)
      let deps: { stop: (paneId: string, how: string) => Promise<unknown> } | undefined
      const { stopFailedRunPanes } = await lift<{ stopFailedRunPanes: (failed?: string) => Promise<void> }>(
        `${check}\n${functionSource('stopFailedRunPanes')}\nreturn { stopFailedRunPanes }`,
        { ...p.scope, acp: { owns: () => false }, runSlots: { current: () => new Map([['a', 'p1']]) }, stopFailedRunPanesFor: async (d: typeof deps) => { deps = d } })
      await stopFailedRunPanes()
      await deps!.stop('p1', 'escape')
      expect(p.keys).toEqual(sent)
    }
  })

  it('a rescue reads a pane left to the user as waiting for one', () => {
    expect(appSource).toMatch(/ resumeMenu: .*\|\| paidGuard\.waits\(pane\.id\),\n/)
  })

  it('asks the same of a waiting message and of the first turn', () => {
    expect(functionSource('deliveryHoldKey')).toContain('paidMenuOnScreen(paneId)')
    expect(functionSource('sendSessionMarkerBootstrap')).toContain('paidMenuOnScreen(pane.id)')
  })

  async function runsCopy(menuAfter: number, wanted = true, held?: string) {
    const p = pane(menuAfter, held)
    const { kickoffCopyInBox } = await lift<{
      kickoffCopyInBox: (paneId: string, text: string, wanted: () => boolean) => { submit: () => HeldCopy }
    }>(`${check}\n${functionSource('kickoffCopyInBox')}\nreturn { kickoffCopyInBox }`, { ...p.scope, ...handOver })
    return { keys: p.keys, press: kickoffCopyInBox('p1', TEXT, () => wanted).submit().pressEnter }
  }

  it("a run's Enter on the copy in the box, and the keys that clear it", async () => {
    const up = await runsCopy(0)
    expect([await up.press(), up.keys]).toEqual([false, []])
    const all = composerClearKeys(TEXT, 80)
    expect(all.length).toBeGreaterThan(2)
    const clearing = await runsCopy(1, false)
    await clearing.press()
    expect(clearing.keys).toEqual(all.slice(0, 1))
    const free = await runsCopy(Infinity, false)
    await free.press()
    expect(free.keys).toEqual(all)
  })

  it.each([[1, 1], [2, 2], [Infinity, Infinity]])('the keys that clear what an interrupt put back, the menu up after %s', async (menuAfter, sent) => {
    const p = pane(menuAfter)
    const { clearInterruptedCopy } = await lift<{ clearInterruptedCopy: (paneId: string, failedAt: number) => Promise<void> }>(
      `${check}\n${functionSource('clearInterruptedCopy')}\nreturn { clearInterruptedCopy }`,
      { ...p.scope, INTERRUPTED_COPY_WAIT_MS: 3_000, pipeline: { state: 'failed' }, paneLastInjectedText: new Map([['p1', TEXT]]) })
    await clearInterruptedCopy('p1', Date.now())
    expect(p.keys).toEqual(composerClearKeys(TEXT, 80).slice(0, sent))
  })

  /** injectText on a pane whose screen `show` says, from the keys so far. */
  async function typing(show: (writes: string[]) => string, opts: { tail?: (writes: string[]) => string; pastes?: boolean; rendered?: () => string; agentKey?: string; quiet?: () => boolean; keyAt?: () => number; queued?: () => string[]; draft?: () => string; scope?: Record<string, unknown> } = {}) {
    const writes: string[] = []
    let clean = 1_000
    const screen = (): string => show(writes)
    const tail = (): string => (opts.tail ?? show)(writes)
    const [onLeft, onDone] = [vi.fn(), vi.fn()]
    const turnAt = new Map<string, number>()
    const paidGuard = createPaidMenuGuard({ agentKey: () => opts.agentKey ?? 'claude', screens: () => [screen(), tail()], onLeft, onDone, quiet: () => opts.quiet?.() ?? false, keysSince: (_pane, at) => (opts.keyAt?.() ?? 0) > at })
    const { injectText } = await lift<{ injectText: (...args: unknown[]) => Promise<boolean> }>(
      `${check}\n${functionSource('injectText')}\nreturn { injectText }`, {
        ...pane(Infinity).scope,
        ...injectChunkSend,
        paneVisibleScreen: screen,
        paidGuard, renderEnvelope, NOTICE_SENDER,
        messaging: { stillQueued: (_id: string, text: string) => (opts.queued?.() ?? []).includes(text) },
        screenShowsLimitMenu, AWAITING_SCREEN_LINES: 25, TERMINAL_AGENT_KEY: 'terminal', LEFT_TEXT_LINES: 200,
        isPaidCommand: () => false,
        backend: { send: async (_type: string, payload: { data?: string }) => {
          if (payload.data !== undefined) { writes.push(payload.data); clean += 200 }
          return { ok: true, payload: { ok: true, pending: 0 } }
        } },
        paneRefs: { p1: { sessionId: 's1', displayStatus: 'idle', cleanBuffer: '', readVisibleScreen: screen, readScreenTail: tail, terminalSize: () => ({ cols: 80, rows: 30 }), isBracketedPasteActive: () => opts.pastes ?? true, draftText: () => opts.draft?.() ?? '' } },
        readPaneShareText: () => opts.rendered?.() ?? '',
        paneClearUpdatePrompt: async () => 'none', userDialogShown: () => false,
        paneCleanBytes: () => clean, agentUsesBracketedPaste: () => true, paneMultilineRefusal: () => false,
        injectionChunks: (body: string) => [body], flattenForInjection: (t: string) => t,
        inputBlocks: { get: () => null, onUnblocked: () => {} }, needsInputWait: () => false,
        // What the watch says of a pane that drew that much more.
        awaitEcho: async () => ({ outcome: 'ready', echo: 'growth' }),
        paneTurnStartedAt: new Map(), paneTurnCompleteAt: new Map(), paneLastActiveAt: turnAt,
        shouldWatchTurn: () => false, blockingDialogShown: () => false, busyLines: () => [], updatePromptOnScreen: () => false,
        confirmWeakSubmit: async (deps: { how: string }) => deps.how,
        ...opts.scope,
      })
    const send = async (text: string, stillWanted?: () => boolean, label = 'agent-msg') => {
      const evidence: Record<string, unknown> = {}
      return { ok: await injectText('s1', text, label, true, undefined, evidence, undefined, stillWanted), evidence }
    }
    return { writes, onLeft, onDone, send, turnAt, paidGuard }
  }
  const MESSAGE = '[Navide] from worker: the CI run on the release branch is green'

  it.each([
    ['all of the menu', PAID], ['only the end of it, in a short pane', PAID.split('\n').slice(-5).join('\n')],
  ])('the Enter after a message, though 200 characters more came up with the menu: %s on screen', async (_what, seen) => {
    const p = await typing((writes) => (writes.length ? seen : box('')), { tail: (writes) => (writes.length ? PAID : box('')) })
    const { ok, evidence } = await p.send(MESSAGE)
    expect(ok).toBe(false)
    expect(p.writes).toEqual([MESSAGE])
    expect(evidence.limitMenu).toBe(true)
  })

  // Menus with nothing to tell them by but how the rows are drawn.
  const UNSURE: [string, string][] = [
    ['no numbers and no keys named', "You've hit your usage limit.\n❯ Upgrade now\n  Wait"],
    ['rows apart', 'Turn on extra usage?\n\n❯ Yes\n\n  No'],
    ['no numbers and a token count under it', "You've hit your usage limit.\n❯ Upgrade now\n  Wait\n  ↑ 2k tokens"],
    ['a dot for a cursor', 'Turn on extra usage?\n● Yes\n○ No'],
    ['many notices under it', `Turn on extra usage?\n> Yes\n  No\n${Array(14).fill('a notice').join('\n')}`],
  ]

  it.each(UNSURE)('no Enter follows a text that is not seen in the box, on a menu with %s, and the user is told once', async (_what, menu) => {
    const p = await typing((writes) => (writes.length ? menu : box('')))
    for (let round = 0; round < 3; round++) {
      const { ok, evidence } = await p.send(MESSAGE)
      expect([ok, evidence.limitMenu, evidence.leftInComposer ?? false]).toEqual([false, true, false])
    }
    expect(p.writes).toEqual([MESSAGE])
    expect(p.onLeft).toHaveBeenCalledOnce()
  })

  it.each(UNSURE)('nothing is typed into a menu with %s', async (_what, menu) => {
    const p = await typing(() => menu)
    expect((await p.send(MESSAGE)).evidence.limitMenu).toBe(true)
    expect(p.writes).toEqual([])
    expect(p.onLeft).toHaveBeenCalledOnce()
  })

  it('a list that a reply can end on too gets the text once and no Enter', async () => {
    const p = await typing(() => "You've hit your usage limit.\n  1. Buy more credits\n  2. Wait\n  ↑ 2k tokens")
    for (let round = 0; round < 3; round++) expect((await p.send(MESSAGE)).evidence.limitMenu).toBe(true)
    expect(p.writes).toEqual([MESSAGE])
    expect(p.onLeft).toHaveBeenCalledOnce()
  })

  it('a row that had the words all along is not the text, the second time either', async () => {
    const menu = 'It is billed on its own.\nSee the docs.\nIt can be turned off.\nIt is off now.\n\n❯ Continue'
    const p = await typing(() => menu)
    for (let round = 0; round < 3; round++) expect((await p.send('Continue')).ok).toBe(false)
    expect(p.writes).not.toContain('\r')
  })

  it('a CLI that takes no paste is typed nothing with a paid row near', async () => {
    const menu = 'What now?\n\n› No\n\n  Buy more credits'
    const keys = await typing(() => menu, { pastes: false })
    await keys.send(MESSAGE)
    expect(keys.writes).toEqual([])
  })

  it('a text left in the box is not typed again: only its Enter goes in once the menu is gone', async () => {
    let up = true
    const p = await typing((writes) => (writes.length && up ? UNSURE[0][1] : box(writes.length === 1 ? MESSAGE : '')))
    expect((await p.send(MESSAGE)).ok).toBe(false)
    up = false
    expect(p.onDone).not.toHaveBeenCalled()
    expect((await p.send(MESSAGE)).ok).toBe(true)
    expect(p.writes).toEqual([MESSAGE, '\r'])
    expect(p.onDone).toHaveBeenCalledOnce()
  })

  it('a text the user submitted by hand meanwhile is not typed again', async () => {
    let up = true
    const p = await typing((writes) => (writes.length && up ? UNSURE[0][1] : box('')), { rendered: () => `> ${MESSAGE}\n● On it.` })
    await p.send(MESSAGE)
    up = false
    p.turnAt.set('p1', Date.now() + 1_000)
    const { ok, evidence } = await p.send(MESSAGE)
    expect([ok, evidence.submit]).toEqual([true, 'unconfirmed'])
    expect(p.writes).toEqual([MESSAGE])
  })

  it.each([
    ["Navide's own envelope around it", renderEnvelope(NOTICE_SENDER, MESSAGE, { includeReplyHint: false }), false],
    ["another sender's envelope around it", renderEnvelope('lead', MESSAGE, { includeReplyHint: false }), true],
    ["Navide's envelope around more than it", renderEnvelope(NOTICE_SENDER, `Not yet: ${MESSAGE}`, { includeReplyHint: false }), true],
    ['more words that end the same', `One more thing. ${MESSAGE}`, true],
  ])('after a text the user submitted by hand, one with %s: typed is %s', async (_what, next, typed) => {
    let up = true
    const p = await typing((writes) => (writes.length === 1 && up ? UNSURE[0][1] : box(writes.at(-1) === next ? next.split('\n').join('\n  ') : '')), { rendered: () => `> ${MESSAGE}\n● On it.` })
    await p.send(MESSAGE)
    up = false
    p.turnAt.set('p1', Date.now() + 1_000)
    expect((await p.send(next)).ok).toBe(true)
    expect(p.writes.includes(next)).toBe(typed)
    expect(p.writes.length > 1).toBe(typed)
  })

  it.each([
    ['no turn since', `> ${MESSAGE}`, -1_000], ['a turn since that is about something else', '> hello', 1_000],
  ])('a text that is gone from the box with %s is typed again', async (_what, rendered, turn) => {
    let up = true
    const p = await typing((writes) => (writes.length === 1 && up ? UNSURE[0][1] : box(writes.length > 1 ? MESSAGE : '')), { rendered: () => rendered })
    await p.send(MESSAGE)
    up = false
    p.turnAt.set('p1', Date.now() + turn)
    await p.send(MESSAGE)
    expect(p.writes.slice(0, 3)).toEqual([MESSAGE, MESSAGE, '\r'])
  })

  it.each([
    ['another agent\'s, in a Claude pane', '/fast', 'agent-msg', 'claude', false],
    ['a new pane\'s task, in a Claude pane', '/code-review ultra', 'mcp-task', 'claude', false],
    ['that turns it off', '/fast off', 'agent-msg', 'claude', true],
    ['another CLI\'s', '/fast', 'agent-msg', 'codex', true],
    ['the user\'s skill', '/code-review ultra', 'skill-cast', 'claude', true],
    ['the user\'s loop', '/fast', 'loop-start', 'claude', true],
    ['the user\'s arena task', '/code-review ultra', 'arena-task', 'claude', true],
    ['the user\'s arena question', '/ultrareview', 'arena-ask', 'claude', true],
    ['an agent\'s cli_multi_ask', '/ultrareview', 'arena-answer', 'claude', false],
    ['the user\'s Continue button', '/fast', 'continue-button', 'claude', true],
    ['a switch\'s own continue', '/fast', 'failover-continue', 'claude', false],
    ['the user\'s loop, but one that buys', '/upgrade', 'loop-start', 'claude', false],
  ])('a command that can draw on extra usage, %s: %s', async (_what, text, label, agentKey, typed) => {
    const p = await typing((writes) => box(writes.at(-1) === text ? text : ''), { agentKey, scope: { isPaidCommand, panes: { value: [{ id: 'p1', agentKey }] } } })
    const { ok, evidence } = await p.send(text, undefined, label)
    expect([ok, !!evidence.commandRefused]).toEqual([typed, !typed])
    expect(p.writes).toEqual(typed ? [text, '\r'] : [])
  })

  it.each([[NOTICE_SENDER, 'arena-ask'], ['lead', 'arena-answer']])('a question of several panes, asked by %s, is typed as %s', async (sender, label) => {
    const injectStandaloneTask = vi.fn(async (..._args: unknown[]) => true)
    const { dispatchAnswerRun } = await lift<{ dispatchAnswerRun: (run: unknown, sender: string) => Promise<void> }>(
      `${functionSource('dispatchAnswerRun')}\nreturn { dispatchAnswerRun }`,
      { NOTICE_SENDER, injectStandaloneTask, createStandaloneRequestedPane: async () => 'p1', heldStarts: { queueTask: () => false }, answerOwnedPanes: new Set() },
    )
    await dispatchAnswerRun({ id: 'r1', workspace: '/w', task: '/ultrareview', candidates: [{ id: 'c1', agent: 'claude', owned: true }] }, sender)
    expect(injectStandaloneTask.mock.calls.map((c) => c.slice(0, 3))).toEqual([['p1', '/ultrareview', label]])
  })

  const SHORT = 'commit and push'
  it.each([
    ['on a line of its own', SHORT, SHORT, `> ${SHORT}\n● On it.`, false],
    ['in the frame of a box', SHORT, SHORT, `│ › ${SHORT}  │\n\nOn it.`, false],
    ['folded in a narrow pane', SHORT, SHORT, '❯ commit\n  and\n  push\n\n● On it.', false],
    ["given again under Navide's name", '繼續', renderEnvelope(NOTICE_SENDER, '繼續', { includeReplyHint: false }), '❯ 繼續\n● On it.', false],
    ['only as part of a sentence', SHORT, SHORT, `> hello\n● I will ${SHORT} it now`, true],
    ['only as the start of another text', SHORT, SHORT, `> ${SHORT} the docs`, true],
    ['only across two of them', SHORT, SHORT, '> commit and\n\npush', true],
  ])('a short text left there and shown since %s', async (_what, left, next, rendered, typed) => {
    let up = true
    const p = await typing((writes) => (writes.length === 1 && up ? UNSURE[0][1] : box(writes.length > 1 && writes.at(-1) === next ? next : '')), { rendered: () => rendered })
    await p.send(left)
    up = false
    p.turnAt.set('p1', Date.now() + 1_000)
    expect((await p.send(next)).ok).toBe(true)
    expect(p.writes).toEqual([left, ...(typed ? [next, '\r'] : [])])
  })

  it.each([
    ['loop-continue', 'over', true, false], ['loop-continue', 'still going', true, true], ['loop-continue', 'not known to be over', false, false],
    ['agent-msg', 'over', true, false],
  ])('what is said again (%s) after the user sent the one left there, its turn %s', async (label, _what, ended, inFlight) => {
    let up = true
    const over = new Map<string, number>()
    const p = await typing((writes) => (writes.length === 1 && up ? UNSURE[0][1] : box(writes.length > 1 && writes.at(-1) === MESSAGE ? MESSAGE : '')), {
      rendered: () => `> ${MESSAGE}\n● Done.`, scope: { paneTurnCompleteAt: over, paneQuietTurnInFlight: () => inFlight } })
    await p.send(MESSAGE, undefined, label)
    up = false
    p.turnAt.set('p1', Date.now() + 1_000)
    if (ended) over.set('p1', Date.now() + 2_000)
    expect((await p.send(MESSAGE, undefined, label)).ok).toBe(true)
    expect(p.writes).toEqual([MESSAGE, ...(label === 'loop-continue' && ended && !inFlight ? [MESSAGE, '\r'] : [])])
  })

  it("another text does not go in behind the one left there: that is queued still, and is cleared first", async () => {
    let up = true
    const p = await typing((writes) => (writes.length === 1 && up ? UNSURE[0][1] : writes.length === 1 ? box(MESSAGE) : box('')), { queued: () => [MESSAGE] })
    await p.send(MESSAGE)
    up = false
    const next = `${MESSAGE}, and so is the next one`
    await p.send(next)
    const clearing = composerClearKeys(MESSAGE, 80)
    expect(p.writes.slice(0, clearing.length + 2)).toEqual([MESSAGE, ...clearing, next])
  })

  it.each([
    ['nothing would send again', [], ''], ['is queued, under what may be a line of the user', [MESSAGE], 'my own words'],
  ])('what was left there and %s is not cleared for another: that one waits', async (_what, queued, draft) => {
    let [up, gone] = [true, false]
    const p = await typing((writes) => (writes.length === 1 && up ? UNSURE[0][1] : box(gone ? '' : MESSAGE)), { quiet: () => true, queued: () => queued, draft: () => draft })
    await p.send(MESSAGE)
    up = false
    for (let round = 0; round < 3; round++) {
      const { ok, evidence } = await p.send('the next one')
      expect([ok, evidence.limitMenu]).toEqual([false, true])
    }
    expect(p.writes).toEqual([MESSAGE])
    expect(p.onLeft).toHaveBeenCalledOnce()
    expect(p.onDone).not.toHaveBeenCalled()
    expect(p.paidGuard.waits('p1')).toBe(true) // not tried again on the same screen
    gone = true // the user sent it
    expect(p.paidGuard.waits('p1')).toBe(false)
    await p.send('the next one')
    expect(p.writes[1]).toBe('the next one')
  })

  it('the keys that clear the one left there stop when a menu comes up', async () => {
    let up = true
    const p = await typing((writes) => (writes.length > 1 ? PAID : up && writes.length ? UNSURE[0][1] : box(writes.length ? '[Pasted text #2 +69 lines]' : '')), { queued: () => [TEXT] })
    await p.send(TEXT)
    up = false
    expect((await p.send(MESSAGE)).evidence.limitMenu).toBe(true)
    expect(p.writes).toEqual([TEXT, composerClearKeys(TEXT, 80)[0]])
  })

  it.each([
    ['a run that is over', {}, () => false],
    ['a text given up on', { awaitEcho: async () => ({ outcome: 'aborted' }) }, undefined],
  ])('the keys that clear the box of %s stop when a menu comes up', async (_what, scope, stillWanted) => {
    const all = composerClearKeys(TEXT, 80)
    expect(all.length).toBeGreaterThan(1)
    for (const [menuAfter, sent] of [[2, 1], [Infinity, all.length]]) {
      const p = await typing((writes) => (writes.length >= menuAfter ? PAID : box(writes.length ? TEXT.split('\n').at(-1)! : '')), { scope })
      expect((await p.send(TEXT, stillWanted)).ok).toBe(false)
      expect(p.writes).toEqual([TEXT, ...all.slice(0, sent)])
    }
  })

  it('a menu that comes up while an earlier prompt is cleared gets neither its keys nor the text', async () => {
    for (const menu of [PAID, UNSURE[1][1]]) {
      let up = false
      const p = await typing(() => (up ? menu : box('')), { scope: {
        paneScreenAgentKey: () => 'claude',
        clearLeftoverPrompt: async (deps: { send: (keys: string) => Promise<void> }) => {
          up = true
          if (menu === PAID) await deps.send('\x15')
        },
      } })
      expect((await p.send(MESSAGE)).evidence.limitMenu, menu).toBe(true)
      expect(p.writes).toEqual([])
    }
  })

  it('Enter waits for a text that is slow to show', async () => {
    let from = 0
    const p = await typing((writes) => {
      if (writes.length && !from) from = Date.now()
      return box(writes.length === 1 && Date.now() - from >= 2_000 ? MESSAGE : '')
    })
    expect((await p.send(MESSAGE)).ok).toBe(true)
    expect(p.writes).toEqual([MESSAGE, '\r'])
    expect(p.onLeft).not.toHaveBeenCalled()
  })

  it('an extra Enter does not follow into a menu', async () => {
    let up = false
    const pressed: boolean[] = []
    const p = await typing((writes) => (up ? UNSURE[1][1] : box(writes.length === 1 ? MESSAGE : '')), { scope: {
      confirmWeakSubmit: async (deps: { how: string; pressEnter: () => Promise<boolean> }) => {
        up = true
        pressed.push(await deps.pressEnter())
        return deps.how
      },
    } })
    await p.send(MESSAGE)
    expect(pressed).toEqual([false])
    expect(p.writes).toEqual([MESSAGE, '\r'])
  })

  // As Claude Code drew it (App.kickoffSubmitEvidence.test.ts has the bytes).
  it('a message of many lines that Claude Code sums up is sent', async () => {
    const p = await typing((writes) => box(writes.length === 1 ? '[Pasted text #2 +58 lines]' : ''))
    expect((await p.send(TEXT)).ok).toBe(true)
    expect(p.writes).toEqual([TEXT, '\r'])
    expect(p.onLeft).not.toHaveBeenCalled()
  })

  // No screen of these with a text pasted in: what is in the box here is made
  // up, and stands for whatever they draw.
  const OTHERS = AGENT_SPECS.map((spec) => spec.agentKey).filter((key) => !['claude', 'terminal'].includes(key))
  it.each(OTHERS)('a message of many lines is sent to %s, whatever it makes of it', async (agentKey) => {
    for (const drawn of ['▤ 58 lines', '']) {
      const p = await typing((writes) => box(writes.length === 1 ? drawn : ''), { agentKey })
      expect((await p.send(TEXT)).ok, drawn).toBe(true)
      expect(p.writes).toEqual([TEXT, '\r'])
      expect(p.onLeft).not.toHaveBeenCalled()
    }
  })

  it.each(OTHERS)('a menu that comes up before its Enter still holds it: %s', async (agentKey) => {
    for (const [, menu] of [['', PAID], ...UNSURE]) {
      const p = await typing((writes) => (writes.length ? `${box('▤ 58 lines')}\n${menu}` : box('')), { agentKey })
      expect((await p.send(TEXT)).ok, menu).toBe(false)
      expect(p.writes).toEqual([TEXT])
    }
  })

  it('a text goes in under a reply about paying', async () => {
    const reply = '● I updated the billing page.\n  You can turn on extra usage in settings.\n'
    const p = await typing((writes) => reply + box(writes.length === 1 ? MESSAGE : ''))
    expect((await p.send(MESSAGE)).ok).toBe(true)
    expect(p.writes).toEqual([MESSAGE, '\r'])
    expect(p.onLeft).not.toHaveBeenCalled()
  })

  it.each(['claude', 'codex'])('a text goes in while a reply about paying is still coming in: %s', async (agentKey) => {
    const during = async (over: string) => {
      const p = await typing((writes) => (writes.length ? `${over}\n${box(writes.length === 1 ? MESSAGE : '')}` : box('')), { agentKey })
      return { p, ok: (await p.send(MESSAGE)).ok }
    }
    const reply = await during('● 已完成版本升級')
    expect([reply.ok, reply.p.writes]).toEqual([true, [MESSAGE, '\r']])
    expect(reply.p.onLeft).not.toHaveBeenCalled()
    for (const [, menu] of [['', PAID], ...UNSURE]) {
      const { p, ok } = await during(menu)
      expect([ok, p.writes], menu).toEqual([false, [MESSAGE]])
    }
  })

  it.each([['codex', MESSAGE], ['codex', '▤ 12 lines']])('a text held under a reply goes in once by itself when the turn is over, and the next one after it: %s, %s', async (agentKey, drawn) => {
    // No frame around the box, or not the text in it: the words of the reply hold the Enter.
    const bare = drawn === MESSAGE ? (inside: string): string => `older output\n\n› ${inside}\n\n  100% context left` : box
    let quiet = false
    const p = await typing((writes) => (writes.length ? `● 已完成版本升級\n${bare(writes.length === 1 ? drawn : '')}` : bare('')), { agentKey, quiet: () => quiet })
    expect((await p.send(MESSAGE)).ok).toBe(false)
    expect(p.paidGuard.waits('p1')).toBe(true)
    expect(p.onLeft).toHaveBeenCalledOnce()
    quiet = true
    expect(p.paidGuard.waits('p1')).toBe(false)
    expect((await p.send(MESSAGE)).ok).toBe(true)
    expect(p.writes).toEqual([MESSAGE, '\r'])
    expect(p.onDone).toHaveBeenCalledOnce()
    expect(p.paidGuard.waits('p1')).toBe(false)
    await p.send('the next one')
    expect(p.writes.slice(0, 3)).toEqual([MESSAGE, '\r', 'the next one'])
  })

  // The end of the text, under a rule that says how many rows are out of view.
  const LOW = `older output\n${'─'.repeat(3)} ↑ 2 more ${'─'.repeat(48)}\n  ${MESSAGE.slice(-40)}\n${rule}\n  ? for shortcuts`

  it('a text of which a low pane shows only the end goes in by its Enter alone after the first one was held', async () => {
    let drawing = true
    const p = await typing((writes) => (!writes.length || writes.length > 1 ? box('') : drawing ? 'older output' : LOW), { quiet: () => true })
    expect((await p.send(MESSAGE)).ok).toBe(false)
    expect(p.writes).toEqual([MESSAGE])
    expect(p.onLeft).toHaveBeenCalledOnce()
    drawing = false
    expect(p.paidGuard.waits('p1')).toBe(false)
    expect((await p.send(MESSAGE)).ok).toBe(true)
    expect(p.writes).toEqual([MESSAGE, '\r'])
    expect(p.onDone).toHaveBeenCalledOnce()
  })

  it('such a text stays with the user when a key was pressed while its Enter still waited for it', async () => {
    let [screen, keyAt] = ['older output', 0]
    const p = await typing((writes) => {
      if (writes.length === 1 && !keyAt) keyAt = Date.now() + 1
      return writes.length ? screen : box('')
    }, { quiet: () => true, keyAt: () => keyAt })
    await p.send(MESSAGE)
    expect(keyAt).toBeLessThan(Date.now())
    screen = LOW
    for (let round = 0; round < 3; round++) expect((await p.send(MESSAGE)).ok).toBe(false)
    expect(p.writes).toEqual([MESSAGE])
  })

  it('neither the text nor an Enter goes into a menu that can charge over or under such a box, the first time or again', async () => {
    for (const [, menu] of [['', PAID], ...UNSURE]) {
      for (const up of [`${LOW}\n\n${menu}`, LOW.replace('older output', () => `older output\n\n${menu}\n`), menu]) {
        const first = await typing((writes) => (writes.length ? up : box('')), { quiet: () => true })
        for (let round = 0; round < 3; round++) expect((await first.send(MESSAGE)).ok, up).toBe(false)
        expect(first.writes, up).toEqual([MESSAGE])
        // Left there for something else, the menu up by the time it is tried again.
        let screen = 'older output'
        const later = await typing((writes) => (writes.length ? screen : box('')), { quiet: () => true })
        await later.send(MESSAGE)
        screen = up
        for (let round = 0; round < 3; round++) expect((await later.send(MESSAGE)).ok, up).toBe(false)
        expect(later.writes, up).toEqual([MESSAGE])
      }
    }
  })

  it.each<[string, { quiet: () => boolean; keyAt?: () => number }, string?]>([
    ['while its turn runs', { quiet: () => false }], ['once the user pressed a key there', { quiet: () => true, keyAt: () => Date.now() }],
    ['with another end in the box', { quiet: () => true }, LOW.replace('green', 'red')],
  ])('such a text stays with the user %s', async (_what, opts, now = LOW) => {
    let screen = 'older output'
    const p = await typing((writes) => (writes.length ? screen : box('')), opts)
    await p.send(MESSAGE)
    screen = now
    for (let round = 0; round < 2; round++) expect((await p.send(MESSAGE)).ok).toBe(false)
    expect(p.writes).toEqual([MESSAGE])
  })

  it('a menu that comes up when the turn is over still gets no Enter', async () => {
    for (const [, menu] of [['', PAID], ...UNSURE]) {
      const bare = (inside: string): string => `older output\n\n› ${inside}\n\n  100% context left`
      let quiet = false
      const p = await typing((writes) => (writes.length ? `● 已完成版本升級\n${bare(MESSAGE)}${quiet ? `\n\n${menu}` : ''}` : bare('')), { quiet: () => quiet })
      await p.send(MESSAGE)
      quiet = true
      for (let round = 0; round < 2; round++) expect((await p.send(MESSAGE)).ok, menu).toBe(false)
      expect(p.writes, menu).toEqual([MESSAGE])
    }
  })

  it('what was left in a pane goes with it, and so does the notice', async () => {
    const paidGuard = { done: vi.fn() }
    const { unregisterPaneMessaging } = await lift<{ unregisterPaneMessaging: (paneId: string, opts?: object) => void }>(
      `${functionSource('unregisterPaneMessaging')}\nreturn { unregisterPaneMessaging }`,
      {
        paidGuard, backend: { send: async () => ({}) }, messaging: { unregisterPane: () => {} }, leftoverStash: { clearPane: () => {} },
        ...Object.fromEntries(['paneBusyReported', 'paneMenuReported', 'paneAwaitingScreen', 'paneRestoredTurnEnds', 'paneTurnEndsPersisted', 'paneIdleSinceLimit', 'paneInterruptStoppedNothing', 'paneTurnStatePersisted', 'pushReadyPanes', 'pushCooldownUntil', 'pushUnclearAt', 'paneInjectedAt'].map((name) => [name, new Map()])),
      })
    unregisterPaneMessaging('p1', { keepPersisted: true })
    expect(paidGuard.done.mock.calls).toEqual([['p1']])
  })

  it.each<[string, (since: number) => string]>([
    ['a menu that comes up before its Enter', (since) => (since < 1_500 ? box('+42 lines') : `${box('+42 lines')}\n${PAID}`)],
    ['a menu with nothing to pay', () => `Which one?\n❯ Keep it\n  Drop it\n${box('+42 lines')}`],
    ['a box that did not change', () => box('')],
    ['a screen that cannot be read', () => ''],
  ])('such a text gets no Enter with %s, and is typed once', async (what, then) => {
    let at = 0
    const p = await typing((writes) => {
      if (!writes.length) return '\n'.repeat(25) + box('')
      at ||= Date.now()
      const screen = then(Date.now() - at)
      return screen && '\n'.repeat(25) + screen
    })
    expect((await p.send(MESSAGE)).ok).toBe(false)
    expect(p.writes).toEqual([MESSAGE])
    expect(p.onLeft).toHaveBeenCalledOnce()
    await p.send(MESSAGE)
    // Only into a box that shows none of it is it typed again; the user has been told.
    expect(p.writes).toEqual(what === 'a box that did not change' ? [MESSAGE, MESSAGE] : [MESSAGE])
    expect(p.onLeft).toHaveBeenCalledOnce()
  })

  it('a message left in the box is told once, waits in the queue, and is not reported as delivered', async () => {
    const screens = { p1: box(''), above: '', hold: 'mid-turn' as string | null }
    const worker = { id: 'p1', agentKey: 'claude', messagingName: 'worker' }
    let turns: { reply: string; screen?: boolean; steps?: object[] }[] = []
    const toasts = { value: [{ id: 7, key: 'left-to-user:p1' }, { id: 8, key: 'left-to-user:p2' }] }
    const [toast, dismissToast] = [vi.fn(), vi.fn()]
    const onLeft = appSource.slice(appSource.indexOf('const paidGuard = createPaidMenuGuard({'))
    const { paidGuard, deliverAgentMessage } = await lift<{
      paidGuard: ReturnType<typeof createPaidMenuGuard>
      deliverAgentMessage: (paneId: string, text: string) => Promise<unknown>
    }>(`${onLeft.slice(0, onLeft.indexOf('\n})\n') + 4)}\n${functionSource('deliverAgentMessage')}\nreturn { paidGuard, deliverAgentMessage }`, {
      createPaidMenuGuard, endsOnPaidMenu, messagingHoldKey: () => screens.hold, AWAITING_SCREEN_LINES: 25, TERMINAL_AGENT_KEY: 'terminal', notifyRestore: { toast, toasts, dismissToast },
      i18n: { global: { t: (key: string, params: object) => `${key} ${JSON.stringify(params)}` } },
      panes: { value: [worker] }, paneScreenAgentKey: (p: { agentKey: string } | undefined) => p?.agentKey,
      paneRefs: { p1: { readScreenTail: () => screens.above || screens.p1 } }, paneVisibleScreen: () => screens.p1,
      acp: { owns: () => false }, paneTurnStartedAt: new Map(), resumeUnconfirmed: () => false, richTurns: { turnsFor: () => turns },
      injectPane: async (_id: string, text: string, _label: string, _nl: boolean, _abort: unknown, evidence: Record<string, unknown>) => {
        paidGuard.gone('p1')
        paidGuard.leave('p1', text, box(''))
        evidence.limitMenu = true
        return false
      },
    })
    for (let round = 0; round < 3; round++) expect(await deliverAgentMessage('p1', MESSAGE)).toBeNull()
    // A CLI on another machine is the one on screen, not the pane's own.
    expect(onLeft).toContain('agentKey: (paneId) => paneScreenAgentKey(')
    expect(toast.mock.calls).toEqual([['msg.left-to-user {"pane":"worker"}', { type: 'info', duration: 0, key: 'left-to-user:p1' }]])
    await deliverAgentMessage('p1', `${MESSAGE}, twice`)
    expect(toast).toHaveBeenCalledTimes(2)
    // The same text again, with its notice closed.
    toasts.value.shift()
    await deliverAgentMessage('p1', `${MESSAGE}, twice`)
    expect(toast).toHaveBeenCalledTimes(3)
    toasts.value.unshift({ id: 7, key: 'left-to-user:p1' })
    // A low pane shows the end of a menu: what is above it is looked at too.
    screens.p1 = box(MESSAGE)
    expect(paidGuard.enterIsTheirs('p1', MESSAGE, box(''))).toBe(false)
    screens.above = PAID
    expect(paidGuard.enterIsTheirs('p1', MESSAGE, box(''))).toBe(true)
    // What its CLI's log has it say is no menu, whichever part of the turn it is; a turn read off the screen tells nothing.
    const words = '付費頁改好了。\n測試都過了。\n請你看一下。'
    screens.above = `● ${words.replace(/\n/g, '\n  ')}\n${box(MESSAGE)}`
    const theirs = (last: typeof turns): boolean => {
      turns = last
      return paidGuard.enterIsTheirs('p1', MESSAGE, box(''))
    }
    // Claude's box alone says that Enter goes to it: with other words in it, it does not.
    expect(theirs([])).toBe(false)
    screens.p1 = box('words of the user')
    expect(theirs([])).toBe(true)
    screens.p1 = box(MESSAGE)
    worker.agentKey = 'codex'
    expect([[], [{ reply: words, screen: true }], [{ reply: '', steps: [{ kind: 'tool_call', input: words }] }]].map(theirs)).toEqual([true, true, true])
    expect([[{ reply: words }], [{ reply: words }, { reply: '' }], ...[{ kind: 'text', text: words }, { kind: 'tool_result', output: words }].map((step) => [{ reply: '', steps: [step] }])].map(theirs)).toEqual([false, false, false, false])
    worker.agentKey = 'claude'
    turns = []
    screens.above = PAID
    // What was left is tried again once nothing holds the pane any more.
    paidGuard.leave('p1', MESSAGE, box(''))
    expect(paidGuard.settled('p1', MESSAGE)).toBe(false)
    screens.hold = null
    expect(paidGuard.settled('p1', MESSAGE)).toBe(true)
    // It stays on screen until a text is submitted.
    expect(dismissToast).not.toHaveBeenCalled()
    paidGuard.done('p1')
    expect(dismissToast.mock.calls).toEqual([[7]])
    paidGuard.done('p1')
    expect(dismissToast).toHaveBeenCalledOnce()
  })

  /** App's own guard, on a pane of `agentKey` that shows the last `height` of `rows`. */
  async function guardOf(agentKey: string, height: number, rows: () => string[]) {
    const readScreenTail = vi.fn((lines: number) => rows().slice(-lines).join('\n'))
    const source = appSource.slice(appSource.indexOf('const paidGuard = createPaidMenuGuard({'))
    const { paidGuard } = await lift<{ paidGuard: ReturnType<typeof createPaidMenuGuard> }>(`${source.slice(0, source.indexOf('\n})\n') + 4)}\nreturn { paidGuard }`, {
      createPaidMenuGuard, endsOnPaidMenu, messagingHoldKey: () => null, AWAITING_SCREEN_LINES: 25, richTurns: { turnsFor: () => [] },
      i18n: { global: { t: (key: string) => key } }, notifyRestore: { toast: vi.fn(), toasts: { value: [] }, dismissToast: vi.fn() }, paneTurnStartedAt: new Map(),
      panes: { value: [{ id: 'p1', agentKey }] }, paneScreenAgentKey: (p: { agentKey: string } | undefined) => p?.agentKey,
      paneRefs: { p1: { readScreenTail } }, paneVisibleScreen: () => rows().slice(-height).join('\n'),
    })
    return { paidGuard, readScreenTail }
  }

  it.each([[3, '✗'], [4, '✗'], [6, '✗'], [4, '>'], [6, '>']])('reads over the top of a narrow Antigravity pane, 25 by 25, with %i long notices under its quota menu, each with a %s', async (notices, mark) => {
    const drawn = [rule, '>', rule, 'Quota limit reached  (Google AI Pro)',
      '> Upgrade to AI Ultra', '  Higher rate limits and faster quota refreshes', '  Add AI credits', '  Purchase top-up credits in your browser',
      '  Switch model', '  Continue with another available model (/model)', '  Not now', '  Wait until quota resets tomorrow at 1:25 PM',
      'Keyboard: ↑/↓ Navigate  enter Select  esc Close', '    auto · Gemini Neon · high',
      ...Array.from({ length: notices }, (_, i) => `${mark} Server ${i} did not answer, so its tools are not there. Try again later.`)]
    const rows = drawn.flatMap((line) => (line === rule ? [rule.slice(0, 25)] : line.match(/.{1,25}(?= |$)/g)!))
    const { paidGuard } = await guardOf('antigravity', 25, () => rows)
    expect(paidGuard.typingIsTheirs('p1', true)).toBe(true)
    expect(paidGuard.enterIsTheirs('p1', MESSAGE)).toBe(true)
    // Any other CLI is read as before: a pane of 25 rows, no further up.
    const other = await guardOf('codex', 25, () => rows)
    other.paidGuard.typingIsTheirs('p1', true)
    expect(other.readScreenTail).not.toHaveBeenCalled()
  })

  it.each([20, 30, 45])('sends to Antigravity in a pane of %i rows, whatever an older reply over its top says of paying', async (height) => {
    let inside = ''
    const { paidGuard } = await guardOf('antigravity', height, () => ['✦ You can buy more credits on the billing page.', '  Or upgrade the plan.',
      ...Array.from({ length: 50 }, (_, i) => `  step ${i} is done`), rule, `> ${inside}`, rule, 'auto · Gemini Neon · high'])
    const before = ['  step 49 is done', rule, '> ', rule, 'auto · Gemini Neon · high'].join('\n')
    expect(paidGuard.typingIsTheirs('p1', true)).toBe(false)
    for (const message of [MESSAGE, 'press enter to select the first row, then tell me']) {
      inside = message
      expect(paidGuard.enterIsTheirs('p1', message, before), message).toBe(false)
    }
  })

  it('sends a text of several rows to Antigravity once its quota menu is closed, with the old one still above', async () => {
    let inside = ['']
    const box = (): string[] => [rule, `> ${inside[0]}`, ...inside.slice(1), rule, 'auto · Gemini Neon · high']
    const { paidGuard } = await guardOf('antigravity', 30, () => [...PAID.split('\n'), ...Array.from({ length: 40 }, (_, i) => `  step ${i} is done`), ...box()])
    const before = ['  step 39 is done', ...box()].join('\n')
    inside = ['please look at the failing test', '  and say what is wrong with it']
    expect(paidGuard.enterIsTheirs('p1', inside.join('\n'), before)).toBe(false)
  })

  const PICKER = ['Select model', '❯ 1. Default (recommended)  For daily work', '  2. Opus 5.5 ✔  Draws from extra usage', '  3. Haiku 5.5  Fastest', '', 'Enter to set as default · Esc to cancel'].join('\n')
  const CONFIRM = ['Switch model?', 'Your next response uses extra usage.', '❯ 1. Yes, switch to Opus 5.5', '  2. No, go back', '', 'Enter to confirm · Esc to cancel'].join('\n')
  const LIMIT = ["You've hit your session limit", 'What do you want to do?', '❯ 1. Stop and wait for limit to reset', '  2. Switch to usage credits', '', 'Enter to confirm · Esc to cancel'].join('\n')
  it.each([
    ['the model list Navide opened is closed, a row with extra usage or not', PICKER, false],
    ["the model switch's own question is closed", CONFIRM, false],
    ['a usage-limit menu gets no Esc', LIMIT, true],
    ['any other menu with a paid row gets no Esc', PAID, true],
  ])('%s', async (_what, screen, theirs) => {
    const { userDialogNotPicker } = await lift<{ userDialogNotPicker: (paneId: string) => boolean }>(
      `${check}\n${functionSource('limitMenuShown')}\n${functionSource('userDialogNotPicker')}\nreturn { userDialogNotPicker }`, {
        ...pane(0).scope, screenShowsLimitMenu, onModelPicker, onModelSwitchConfirm, AWAITING_SCREEN_LINES: 25,
        panes: { value: [{ id: 'p1', agentKey: 'claude' }] }, userDialogShown: () => false,
        paneVisibleScreen: () => screen, paneRefs: { p1: { readScreenTail: () => screen, readVisibleScreen: () => screen } },
      })
    expect(userDialogNotPicker('p1')).toBe(theirs)
  })
})
