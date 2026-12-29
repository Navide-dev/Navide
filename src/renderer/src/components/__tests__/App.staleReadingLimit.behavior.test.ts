// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import type { UsageSnapshot } from '../../composables/useUsage'
import { readingIsCurrent } from '../../composables/useUsage'
import { QUOTA_READING_VETO, detectUsageLimit, isDismissedUsageLimit, limitWindowKind, usageLimitDue } from '../../lib/cliUsageLimit'
import { unseenTail } from '../../lib/loopPrompt'
import { judgeReading, quotaSemanticsFor } from '../../lib/quotaFailover'

// 12-26: panes stopped at the weekly limit while the account's reading, minutes
// old, said 96 %. The reading overruled the CLI and nothing switched until one
// said 100 %. The words are the same when a resumed pane repaints them, so what
// decides is the turn: a limit just hit has ended one, a repaint has not.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const js = (code: string): string =>
  ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText

const FUNCTIONS = ['noteErroredTurn', 'dropRepaintedLimit', 'limitBackedByErroredTurn', 'reportErroredTurn', 'lightErroredTurnLimit', 'checkUsageLimitNow', 'checkUsageLimitOnce',
  'checkPaneUsageLimit', 'clearUsageLimitAfterTurn', 'clearPaneUsageLimit', 'paneQuotaReading', 'paneOwnReading', 'paneLimitSlot',
  'startPaneHealthWatcher', 'stopPaneHealthWatcher', 'persistPaneTurnEnds', 'paneLimitEndedAt', 'paneUserInterruptedAt', 'noteTurnEndedNormally', 'noteActivityForTurnEnds']
const CONSTS = ['API_ERROR_TURN_ENDS', 'REPAINTED_LIMIT_REASONS', 'USAGE_LIMIT_RECHECK_MS', 'ERRORED_TURN_HOLD_MS', 'ERRORED_TURN_FRESH_MS']
const declared = ast.statements.filter((node) =>
  (ts.isFunctionDeclaration(node) && FUNCTIONS.includes(node.name?.text ?? ''))
  || (ts.isVariableStatement(node) && CONSTS.includes(node.declarationList.declarations[0].name.getText(ast))))
const activity = (ast.statements.find((node) => ts.isExpressionStatement(node) && ts.isCallExpression(node.expression)
  && node.expression.expression.getText(ast) === 'backend.on'
  && node.expression.arguments[0]?.getText(ast) === "'agent.activity'") as ts.ExpressionStatement).expression as ts.CallExpression

const START = Date.parse('2026-12-26T04:20:00+08:00')
const MINUTE = 60_000
const SENTENCE = "You've hit your weekly limit · resets Dec 31 at 8pm (Asia/Taipei)"
const iso = (at: number): string => new Date(at).toISOString()

function reading(usedPercent: number, at: number): UsageSnapshot {
  return {
    provider: 'claude', status: 'ok', planType: null, error: null, fetchedAt: iso(at),
    windows: [
      { kind: 'session', label: '5h', usedPercent: 10, resetsAt: null },
      { kind: 'weekly', label: '7d', usedPercent, resetsAt: '2026-12-31T12:00:00Z' },
    ],
  } as UsageSnapshot
}

/** One claude pane whose process started at START; `snap.value` is its account's reading. */
function app(first: UsageSnapshot | undefined) {
  const snap = { value: first }
  const screen = { text: '' }
  const active = { slot: 'old' }
  const pane = {
    id: 'p', agentKey: 'claude', profileId: 'old', workspacePath: '/ws', loopActive: true,
    usageLimitAt: null as number | null, usageLimitUntil: null as number | null, loopWaitUntil: null as number | null,
  }
  const report = vi.fn(async (_r: { erroredAt?: number | null }): Promise<{ incident: { reason: string | null } } | null> => null)
  const raise = vi.fn()
  const resume = vi.fn(async () => {})
  const switching = { on: false }
  const paneHealthWatchers = new Map<string, any>()
  const scope: Record<string, unknown> = {
    panes: ref([pane]), paneHealthWatchers, carriedLimitDismissals: new Map(), loopFailoverResumeArmed: new Map(),
    paneRefs: { p: { get cleanBuffer() { return screen.text } } },
    paneCleanBytes: () => screen.text.length,
    unseenTail,
    accountUsageFor: () => snap.value, readingIsCurrent, judgeReading, quotaSemanticsFor,
    detectUsageLimit, QUOTA_READING_VETO, isDismissedUsageLimit, limitWindowKind, usageLimitDue,
    paneAccountFixed: () => false, cliProfilesApi: { defaultProfileId: () => active.slot },
    refreshUsage: vi.fn(), raiseFromQuotaReading: raise, accountReadingSpent: () => false,
    releaseExhaustedPin: vi.fn(), resumeAfterQuotaReset: resume, fireLoopResume: vi.fn(),
    sendQuiet: async () => null, quotaExhaustedPayload: () => ({}), quotaFailover: { report, agentHasActiveTransaction: () => switching.on },
    PANE_HEALTH_POLL_MS: 5000, PANE_HEALTH_TAIL_CHARS: 2000,
    switchPending: { turn: () => {} },
    // What the pane was on before: App.sessionMisattach.
    pinsSessionAtLaunch: () => false, noteSessionBefore: () => {},
    // How the last turn ended, kept with the pane's record: nothing to read back here.
    paneRestoredTurnEnds: new Map(), paneTurnEndsPersisted: new Map(), paneIdleSinceLimit: new Set(), paneInterruptStoppedNothing: new Map(), paneTurnInterruptedAt: new Map(), paneLastActiveAt: new Map(),
    paneTurnActiveAt: new Map(), isLocalWorkspace: () => true, backend: { send: async () => ({}) },
    switchedOnPaidMenu: new Set<string>(), paneOnPaidLimitMenu: () => false,
    // Everything after the limit half of the handler is out of scope here.
    panePendingSubagents: { set: () => { throw new Error('stop') } },
    questionActionFor: () => { throw new Error('stop') },
  }
  const names = declared.flatMap((node) => ts.isFunctionDeclaration(node) ? [node.name!.text] : [])
  const run = new Function(...Object.keys(scope), `${js(declared.map((node) => node.getText(ast)).join('\n'))}
    ${js(`const handler = ${activity.arguments[1].getText(ast)}`)}
    return { ${names.join(',')}, handler }`)(...Object.values(scope)) as Record<string, (...args: any[]) => any>
  run.startPaneHealthWatcher('p')
  const watcher = paneHealthWatchers.get('p')
  clearInterval(watcher.timer)
  watcher.warmedUp = true
  const turnEnd = (detail: string, timestamp = '', text = '', superseded = false): void => {
    try { run.handler({ event_type: 'turn_complete', pane_id: 'p', detail, timestamp, text, superseded }) } catch { /* past the limit half */ }
  }
  return {
    pane: pane as typeof pane & { resumeContinueAvailable?: boolean }, snap, active, report, raise, resume, switching, run, watcher, turnEnd, fireLoopResume: scope.fireLoopResume,
    /** The log's record that the limit ended the pane's turn just now. */
    limitHit: () => turnEnd('api_error', iso(Date.now()), SENTENCE),
    print: (text: string) => { screen.text += text },
    /** One tick of the five-second health poll. */
    poll: () => run.checkPaneUsageLimit(pane, screen.text, screen.text.length, watcher),
  }
}

const at = (minutes: number): void => { vi.setSystemTime(START + minutes * MINUTE) }
beforeEach(() => { vi.useFakeTimers(); at(0) })
afterEach(() => vi.useRealTimers())

describe('a limit just printed, while the reading taken before it says 96 %', () => {
  it('is reported once the conversation log says it ended the turn', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(9)
    h.print(SENTENCE)
    h.limitHit()
    expect(h.report).toHaveBeenCalledTimes(1)
    expect(h.report).toHaveBeenCalledWith(expect.objectContaining({
      source: 'cli-text', text: expect.stringContaining('weekly limit'), erroredAt: START + 9 * MINUTE,
    }))
    expect(h.pane.usageLimitAt).toBeNull()
  })

  it('lights the limit only once the backend is switching', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(9)
    h.run.lightErroredTurnLimit('p')
    expect(h.pane.usageLimitAt).toBeNull()
    h.limitHit()
    h.run.lightErroredTurnLimit('p')
    expect(h.pane.usageLimitAt).toBe(START + 9 * MINUTE)
    expect(h.pane.usageLimitUntil).not.toBeNull()
  })

  it('goes on as without it when the backend does not switch: the reading of 100 % is reported', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(9)
    h.print(SENTENCE)
    h.limitHit()
    at(12)
    h.snap.value = reading(100, START + 12 * MINUTE)
    h.poll()
    expect(h.pane.usageLimitAt).toBeNull()
    expect(h.raise).toHaveBeenCalled()
  })

  it.each(['before', 'after'])('is reported once when the hook comes in %s the log', (order) => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(9)
    h.print(SENTENCE)
    h.poll()
    if (order === 'before') h.turnEnd('hook:stop_failure')
    expect(h.report).not.toHaveBeenCalled()
    vi.setSystemTime(START + 9 * MINUTE + 3000)
    h.turnEnd('api_error', iso(START + 9 * MINUTE), SENTENCE)
    if (order === 'after') h.turnEnd('hook:stop_failure')
    vi.advanceTimersByTime(1000)
    h.poll()
    expect(h.report).toHaveBeenCalledTimes(1)
  })

  it('says nothing of the turn when the reading would not overrule the words', () => {
    const h = app(reading(100, START - 5 * MINUTE))
    at(9)
    h.print(SENTENCE)
    h.limitHit()
    expect(h.report).toHaveBeenCalledTimes(1)
    expect(h.report.mock.calls[0][0].erroredAt ?? null).toBeNull()
  })

  it('stands under a reading of 96 % while the switch runs, and goes without a resume when that fails', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(9)
    h.print(SENTENCE)
    h.limitHit()
    h.switching.on = true
    h.run.lightErroredTurnLimit('p')
    at(11)
    h.snap.value = reading(96, START + 11 * MINUTE)
    h.poll()
    expect(h.run.limitBackedByErroredTurn('p')).toBe(true)
    expect(h.pane.usageLimitAt).not.toBeNull()
    h.switching.on = false
    h.poll()
    expect(h.pane.usageLimitAt).toBeNull()
    expect(h.resume).not.toHaveBeenCalled()
  })

  it('goes when a turn ends normally', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(9)
    h.print(SENTENCE)
    h.limitHit()
    h.run.lightErroredTurnLimit('p')
    expect(h.pane.usageLimitAt).not.toBeNull()
    h.turnEnd('hook:stop')
    expect(h.pane.usageLimitAt).toBeNull()
    expect(h.run.limitBackedByErroredTurn('p')).toBe(false)
  })
})

describe('the same words with no turn they ended', () => {
  it('a resumed pane repainting them stays under the new account\'s reading', () => {
    const h = app(reading(39, START + MINUTE))
    at(2)
    h.print(SENTENCE)
    h.poll()
    expect(h.report).not.toHaveBeenCalled()
    expect(h.pane.usageLimitAt).toBeNull()
  })

  it('the 12-26 case: resumed 15-26 s ago, no reading yet, reported without a turn behind it', () => {
    // The fifteen false records of that switch. The backend rejects these
    // inside its own 180 s; nothing here may claim they ended a turn.
    const h = app(undefined)
    vi.setSystemTime(START + 20_000)
    h.print(SENTENCE)
    h.turnEnd('api_error', iso(START - 10 * MINUTE), SENTENCE)
    h.poll()
    expect(h.report).toHaveBeenCalledTimes(1)
    expect(h.report.mock.calls[0][0].erroredAt ?? null).toBeNull()
  })

  it('the old conversation read again does not count as a turn of this process', () => {
    const h = app(reading(39, START - 20 * MINUTE))
    at(1)
    h.print(SENTENCE)
    h.turnEnd('api_error', iso(START - 10 * MINUTE), SENTENCE)
    h.turnEnd('api_error', '', SENTENCE)
    h.poll()
    expect(h.report).not.toHaveBeenCalled()
  })

  it('a turn that failed before the reading was taken does not outrank it', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(3)
    h.watcher.warmedUp = false
    h.limitHit()
    h.watcher.warmedUp = true
    h.snap.value = reading(39, START + 3 * MINUTE + 20_000)
    vi.setSystemTime(START + 3 * MINUTE + 30_000)
    h.print(SENTENCE)
    h.poll()
    expect(h.report).not.toHaveBeenCalled()
  })

  it('a turn that failed on the previous account does not count for this one', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(3)
    h.watcher.warmedUp = false
    h.limitHit()
    h.watcher.warmedUp = true
    h.active.slot = 'new'
    h.print(SENTENCE)
    h.poll()
    expect(h.report).not.toHaveBeenCalled()
  })

  it('a turn another API error ended does not count, quoted words or not', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(3)
    h.turnEnd('api_error', iso(START + 3 * MINUTE), 'API Error: Connection error.')
    h.print(`The notice reads: ${SENTENCE}`)
    h.poll()
    expect(h.report).not.toHaveBeenCalled()
  })

  it.each([false, true])('a hook names no error: words quoted minutes later do not count (the log first: %s)', (logged) => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(3)
    if (logged) h.turnEnd('api_error', iso(START + 3 * MINUTE), 'API Error: Connection error.')
    h.turnEnd('hook:stop_failure')
    at(8)
    h.print(`The notice reads: ${SENTENCE}`)
    h.poll()
    expect(h.report).not.toHaveBeenCalled()
  })

  it('a limit of ten minutes ago told again by a restarted backend does not count', () => {
    const h = app(reading(39, START + 2 * MINUTE))
    at(13)
    h.turnEnd('api_error', iso(START + 3 * MINUTE), SENTENCE)
    h.print(SENTENCE)
    h.poll()
    expect(h.report).not.toHaveBeenCalled()
    expect(h.run.limitBackedByErroredTurn('p')).toBe(false)
  })

  it('a turn the CLI went on with does not count', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(3)
    h.print(SENTENCE)
    h.turnEnd('api_error', iso(START + 3 * MINUTE), SENTENCE, true)
    h.poll()
    expect(h.report).not.toHaveBeenCalled()
  })

  it('a repaint minutes after the turn does not count, once it was dismissed', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(3)
    h.limitHit()
    expect(h.report).toHaveBeenCalledTimes(1)
    h.pane.usageLimitAt = h.pane.usageLimitUntil = null
    at(8)
    h.print(SENTENCE)
    h.poll()
    expect(h.report).toHaveBeenCalledTimes(1)
  })

  it('words quoted in a turn that ended normally do not count', () => {
    const h = app(reading(96, START - 5 * MINUTE))
    at(3)
    h.print(`The notice reads: ${SENTENCE}`)
    h.poll()
    h.turnEnd('hook:stop')
    h.poll()
    expect(h.report).not.toHaveBeenCalled()
  })
})

describe('the backend says the words are the previous account\'s, drawn again', () => {
  const settle = (): Promise<unknown> => vi.advanceTimersByTimeAsync(0)

  it.each(['cli-text-switch-grace', 'cli-text-pane-repaint'])('%s: the mark goes, and may come back', async (reason) => {
    const h = app(undefined)
    vi.setSystemTime(START + 20_000)
    h.report.mockResolvedValue({ incident: { reason } })
    h.print(SENTENCE)
    h.poll()
    expect(h.pane.usageLimitAt).not.toBeNull()
    await settle()
    expect(h.pane.usageLimitAt).toBeNull()
    expect(h.watcher.dismissedLimitUntil).toBeNull()
  })

  it('the mark stays when the limit ended a turn of this process', async () => {
    const h = app(undefined)
    vi.setSystemTime(START + 20_000)
    h.report.mockResolvedValue({ incident: { reason: 'cli-text-switch-grace' } })
    h.print(SENTENCE)
    h.limitHit()
    await settle()
    expect(h.report).toHaveBeenCalledTimes(1)
    expect(h.pane.usageLimitAt).not.toBeNull()
  })

  it.each([null, 'cli-text-usage-has-headroom'])('the mark stays for any other answer: %s', async (reason) => {
    const h = app(undefined)
    vi.setSystemTime(START + 20_000)
    h.report.mockResolvedValue(reason === null ? null : { incident: { reason } })
    h.print(SENTENCE)
    h.poll()
    await settle()
    expect(h.pane.usageLimitAt).not.toBeNull()
  })

  it.each([['parked by this mark', false], ['parked before it', true]])('a loop %s', async (_name, before) => {
    const h = app(undefined)
    vi.setSystemTime(START + 20_000)
    h.report.mockResolvedValue({ incident: { reason: 'cli-text-switch-grace' } })
    // What the real limit named, read from the same words.
    if (before) h.pane.loopWaitUntil = (detectUsageLimit('claude', SENTENCE, Date.now(), { reading: undefined }) as { resumeAt: number }).resumeAt
    h.print(SENTENCE)
    h.poll()
    if (before) expect(h.pane.usageLimitUntil).toBe(h.pane.loopWaitUntil)
    h.pane.loopWaitUntil = h.pane.usageLimitUntil
    await settle()
    expect(h.pane.usageLimitAt).toBeNull()
    // Only the user starts again a loop the real limit had stopped.
    expect(h.fireLoopResume).toHaveBeenCalledTimes(before ? 0 : 1)
    expect(h.pane.resumeContinueAvailable ?? false).toBe(before)
  })

  it('a loop about to retry keeps its time and needs no Continue', async () => {
    const h = app(undefined)
    vi.setSystemTime(START + 20_000)
    h.report.mockResolvedValue({ incident: { reason: 'cli-text-switch-grace' } })
    const retryAt = Date.now() + MINUTE
    h.pane.loopWaitUntil = retryAt
    h.print(SENTENCE)
    h.poll()
    await settle()
    expect(h.pane.usageLimitAt).toBeNull()
    expect(h.pane.loopWaitUntil).toBe(retryAt)
    expect(h.pane.resumeContinueAvailable).toBeUndefined()
    expect(h.fireLoopResume).not.toHaveBeenCalled()
  })

  it('a mark lit since by something else is left alone', async () => {
    const h = app(undefined)
    vi.setSystemTime(START + 20_000)
    h.report.mockResolvedValue({ incident: { reason: 'cli-text-switch-grace' } })
    h.print(SENTENCE)
    h.poll()
    h.pane.usageLimitAt = START + 30_000
    await settle()
    expect(h.pane.usageLimitAt).toBe(START + 30_000)
  })
})
