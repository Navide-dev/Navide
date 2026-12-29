// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import { quotaHoldsMessages } from '../../lib/claudeLimitMenu'
import { questionActionFor } from '../../lib/cliAwaitingInput'
import { isReplayedTurnComplete } from '../../lib/completion'
import { markerTurnActionFor, markerTurnEnds, markerTurnOver } from '../../lib/sessionMarkerTurn'
import { AGENT_SPECS } from '../../platform/plugin-shell/agents'

// Mounting App starts backend/terminal/settings lifecycles, so — like the other
// App.*.test.ts files — these assert against the source text. The decision
// itself is unit-tested in lib/__tests__/sessionMarkerTurn.test.ts; what is
// checked here is the wiring, i.e. that the marker gate is actually armed by
// the bootstrap and that every side effect it is supposed to drop consults it.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

// Matched as a pattern, not a literal line: the call's arguments have been
// wrapped across lines before, and reflowing them is not a behaviour change.
// What is owned here is that the idle timestamp is recorded for THIS pane.
const RECORD_TURN_COMPLETE = /recordTurnComplete\(\s*paneTurnCompleteAt,\s*ev\.pane_id\b/

function fnBody(header: string): string {
  const start = appSource.indexOf(header)
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n}\n', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

function activityHandler(): string {
  const start = appSource.indexOf("backend.on('agent.activity'")
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('backend.on(', start + 1)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

describe('session-marker gate wiring', () => {
  it('the bootstrap arms the gate only after the marker was actually sent', () => {
    const body = fnBody('async function sendSessionMarkerBootstrap(')
    expect(body).toContain('pane.markerReplyPending = true')
    // Armed after the Enter that submits the marker, never on an early return.
    expect(body.indexOf("data: '\\r'")).toBeLessThan(body.indexOf('pane.markerReplyPending = true'))
    expect(body).toContain('pane.markerTurnOpen = true')
  })

  it('the bootstrap holds for a keystroke-swallowing dialog before it pastes', () => {
    const body = fnBody('async function sendSessionMarkerBootstrap(')
    const hold = body.indexOf('paneScreenBlocked(pane.id)')
    const paste = body.indexOf('BRACKETED_PASTE_START + markerText')
    expect(hold).toBeGreaterThan(-1)
    // Checked after the CLI settled (a dialog is part of its first screen)
    // and before anything is typed; an unanswered dialog means no marker,
    // never a marker pasted into the dialog.
    expect(body.indexOf('await waitForQuiet(pane.id, 1000, 8000)')).toBeLessThan(hold)
    expect(hold).toBeLessThan(paste)
    const held = body.slice(hold, paste)
    expect(held).toContain('waitForBlockingDialogClear(pane.id, BLOCKING_DIALOG_TIMEOUT_MS)')
    expect(held).toContain('return false')
    // Answering the dialog redraws the screen: settle again before the paste.
    expect(held.indexOf('waitForBlockingDialogClear')).toBeLessThan(held.lastIndexOf('await waitForQuiet(pane.id, 1000, 8000)'))
  })

  // The marker's Enter would pick whatever row the cursor is on. Run as
  // written, with its surroundings replaced.
  const PAID_MENU = '  What do you want to do?\n\n› 1. Buy more credits\n  2. Wait\n\n  Press enter to confirm or esc to cancel'
  it.each([
    ['is typed and submitted at a prompt', ['', ''], true, ['<marker>', '\r']],
    ['is not typed into a menu with a paid row', [PAID_MENU], false, []],
    ['is not submitted when such a menu came up after the paste', ['', PAID_MENU], false, ['<marker>']],
  ])('the marker %s', async (_what, screens, sent, typed) => {
    const send = vi.fn(async (_type: string, _payload: { data?: string }) => ({}))
    const scope: Record<string, unknown> = {
      heldStarts: { settled: async () => {} }, sessionMarkerLine: () => '<marker>', dismissStartupDialog: async () => {},
      DISMISS_TIMEOUT_MS: 0, BLOCKING_DIALOG_TIMEOUT_MS: 0, waitForStartupActivity: async () => true, waitForQuiet: async () => {},
      paneAlive: () => true, paneScreenBlocked: () => false, workspaceTrustShown: () => false, waitForBlockingDialogClear: async () => true,
      hasDetectedCodexSession: () => false, paneRefs: { p1: { sessionId: 't1' } }, backend: { send },
      paneClearUpdatePrompt: async () => 'none', updatePromptOnScreen: () => false, sleep: async () => {},
      BRACKETED_PASTE_START: '', BRACKETED_PASTE_END: '', pipelineLog: () => {}, echoTimeoutFor: () => 6_000,
      paneVisibleScreen: () => '❯ ', paidGuard: createPaidMenuGuard({ agentKey: () => 'claude', screens: () => [`${'─'.repeat(40)}\n❯ ${send.mock.calls.some(([type]) => type === 'terminal.input') ? '<marker>' : ''}\n${'─'.repeat(40)}`], onLeft: () => {} }),
      paidMenuOnScreen: () => quotaHoldsMessages({ agentKey: 'kimi', screen: screens.shift() ?? '' }),
    }
    const js = ts.transpileModule(`${fnBody('async function sendSessionMarkerBootstrap(')}\n}`, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
    }).outputText
    const run = new Function(...Object.keys(scope), `${js}\nreturn sendSessionMarkerBootstrap`)(...Object.values(scope))
    expect(await run({ id: 'p1', agentKey: 'kimi' }, '[t]')).toBe(sent)
    expect(send.mock.calls.filter(([type]) => type === 'terminal.input').map(([, payload]) => payload.data)).toEqual(typed)
  })

  const menu = 'Turn on extra usage?\n\n❯ Yes\n\n  No'
  it.each<[string, (typed: string[], looks: number) => string, string[], boolean]>([
    ['is left in the box when it is not seen there, on a screen about paying', (typed) => (typed.length ? menu : '❯ '), ['<marker>'], false],
    ['is not typed on a screen about paying', () => menu, [], false],
    ['is submitted once a slow CLI shows it', (typed, looks) => `${'─'.repeat(40)}\n❯ ${typed.length && looks > 5 ? '<marker>' : ''}\n${'─'.repeat(40)}`, ['<marker>', '\r'], true],
  ])('the marker %s', async (_what, show, keys, ok) => {
    const typed: string[] = []
    const onLeft = vi.fn()
    let looks = 0
    const screen = (): string => show(typed, looks)
    const scope: Record<string, unknown> = {
      heldStarts: { settled: async () => {} }, sessionMarkerLine: () => '<marker>', dismissStartupDialog: async () => {},
      DISMISS_TIMEOUT_MS: 0, BLOCKING_DIALOG_TIMEOUT_MS: 0, waitForStartupActivity: async () => true, waitForQuiet: async () => {},
      paneAlive: () => true, paneScreenBlocked: () => false, workspaceTrustShown: () => false, waitForBlockingDialogClear: async () => true,
      hasDetectedCodexSession: () => false, paneRefs: { p1: { sessionId: 't1' } },
      backend: { send: async (type: string, payload: { data?: string }) => { if (type === 'terminal.input') typed.push(payload.data ?? ''); return {} } },
      paneClearUpdatePrompt: async () => 'none', updatePromptOnScreen: () => false, sleep: async () => { if (typed.length) looks++ },
      BRACKETED_PASTE_START: '', BRACKETED_PASTE_END: '', pipelineLog: () => {}, echoTimeoutFor: () => 6_000,
      paneVisibleScreen: screen, paidMenuOnScreen: () => false, paidGuard: createPaidMenuGuard({ agentKey: () => 'claude', screens: () => [screen()], onLeft }),
    }
    const js = ts.transpileModule(`${fnBody('async function sendSessionMarkerBootstrap(')}\n}`, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
    }).outputText
    const run = new Function(...Object.keys(scope), `${js}\nreturn sendSessionMarkerBootstrap`)(...Object.values(scope))
    expect(await run({ id: 'p1', agentKey: 'kimi' }, '[t]')).toBe(ok)
    expect(typed).toEqual(keys)
    expect(onLeft).toHaveBeenCalledTimes(ok ? 0 : 1)
  })

  it('the hold never answers the dialog on the user\'s behalf', () => {
    const body = fnBody('async function waitForBlockingDialogClear(')
    expect(body).not.toContain('terminal.input')
    expect(body).not.toContain("'\\r'")
  })

  it('a fresh restore types the marker like a manual spawn does', () => {
    // A restart that cannot resume (no session id, or the user chose fresh)
    // opens a NEW conversation; only this path used to leave it unmarked, so
    // the pane could never be resumed again after the next restart.
    const body = fnBody('async function performRealizeRestoredPane(')
    const resumeBranch = body.indexOf('if (isResume) {')
    const send = body.indexOf('void sendSessionMarkerBootstrap(fresh')
    expect(resumeBranch).toBeGreaterThan(-1)
    expect(send).toBeGreaterThan(resumeBranch)
    const gate = body.slice(resumeBranch, send)
    // Only the non-resume branch, and the same gate onManualSpawn applies.
    expect(gate).toContain('} else {')
    expect(gate).toContain('fresh.sessionMarker')
    expect(gate).toContain('!fresh.roleKey && !fresh.kickoffPrompt')
    expect(gate).toContain("fresh.agentKey !== 'terminal'")
  })

  it('the activity handler consults the gate and disarms it', () => {
    const body = activityHandler()
    expect(body).toContain('markerTurnActionFor(ev)')
    expect(body).toContain('markerPane.markerReplyPending = undefined')
    expect(body).toContain("markerReply = action === 'suppress'")
  })

  it('a marker reply never chimes done, names the pane, or carries MSG blocks', () => {
    const body = activityHandler()
    // Matched loosely: what this test owns is that `markerReply` guards the
    // chime, not which other conditions share the same `if`.
    expect(body).toMatch(/if \(!markerReply[^)]*\) scheduleDoneNotify\(/)
    expect(body).toContain("onTurnCompleteForMessaging(ev.pane_id, markerReply ? '' : (ev.text ?? '')")
    const fallback = body.slice(body.indexOf('Auto-name fallback'))
    expect(fallback).toContain('!markerReply')
  })

  it('keeps the bookkeeping a real idle pane still needs', () => {
    const body = activityHandler()
    // The pane genuinely went idle, so the badge and the turn timestamp must
    // stay truthful — only the user-facing effects are dropped.
    expect(body).toMatch(RECORD_TURN_COMPLETE)
    expect(body).toContain('markTurnComplete?.(ev.output_backlog_bytes ?? 0)')
    // Not "appears somewhere in a 360-line handler": the enclosing conditions
    // are what this owns. Everything between the turn_complete branch and the
    // call has to be the superseded check and nothing else — a marker guard
    // spelled `if (!markerReply && !ev.superseded)` satisfied every loose form
    // of this assertion while doing the exact thing it forbids.
    const turnComplete = body.slice(body.indexOf("if (ev.event_type === 'turn_complete') {"))
    const upToRecord = turnComplete.slice(0, turnComplete.search(RECORD_TURN_COMPLETE))
    expect(upToRecord, 'a marker guard on the turn timestamp').not.toContain('markerReply')
    expect(upToRecord.trimEnd().endsWith('if (!ev.superseded) {')).toBe(true)
    // The badge reset is unguarded entirely — the pane really did go idle.
    const upToBadge = turnComplete.slice(0, turnComplete.indexOf('markTurnComplete?.(ev.output_backlog_bytes ?? 0)'))
    expect(upToBadge.slice(upToBadge.lastIndexOf('\n'))).not.toContain('markerReply')
  })
})

// Every CLI that gets the marker answers it in words of its own, often a
// question. Each row is what its reader reports for that turn (cli_vendors/*.py),
// run through the handler's own lines.
describe('the answer to the marker is never the agent asking the user', () => {
  type Event = { event_type: string; detail: string; text?: string; timestamp?: string }
  const ASKS = 'Got it. What would you like to work on?'
  const said = (detail: string, text = ASKS): Event => ({ event_type: 'turn_complete', detail, text })
  const prompt = (detail = 'user', text = ''): Event => ({ event_type: 'agent_active', detail, text })
  const VENDORS: Record<string, Event[]> = {
    aider: [prompt('prompt'), said('usage'), said('usage')], // one per message
    antigravity: [prompt(), said('assistant'), { event_type: 'agent_active', detail: 'step-15' }, said('assistant')],
    copilot: [prompt(), said('turn_end'), said('turn_end')],
    cursor: [said('assistant'), said('assistant')], // drops the marker's own record
    droid: [prompt(), said('completed')],
    goose: [prompt(), said('assistant')],
    kilo: [prompt(), said('assistant')],
    kimi: [prompt('prompt'), said('ended')],
    muse: [prompt(), said('completed')],
    opencode: [prompt(), said('assistant')],
    pi: [prompt(), said('idle')],
    qwen: [prompt(), said('idle')],
  }

  function pane(armed = true, more: Record<string, unknown> = {}) {
    const body = activityHandler()
    const start = body.indexOf('  let markerReply = false')
    const end = body.indexOf('\n', body.indexOf('clearQuestion?.()'))
    expect(start).toBeGreaterThan(-1)
    expect(end).toBeGreaterThan(start)
    const js = ts.transpileModule(body.slice(start, end), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
    const p: Record<string, unknown> = { id: 'p1', ...(armed ? { markerReplyPending: true, markerTurnOpen: true } : {}), ...more }
    let asking = false
    const scope = {
      panes: { value: [p] }, markerTurnActionFor, markerTurnEnds, markerTurnOver, questionActionFor, isReplayedTurnComplete, TURN_TEXT_REPLAY_TOLERANCE_MS: 60_000,
      paneRefs: { p1: { markQuestion: () => { asking = true }, clearQuestion: () => { asking = false } } },
    }
    const run = new Function(...Object.keys(scope), 'ev', js)
    return (ev: Event): boolean => { run(...Object.values(scope), { pane_id: 'p1', ...ev }); return asking }
  }

  it('covers every CLI that gets the marker', () => {
    expect(Object.keys(VENDORS).sort()).toEqual(AGENT_SPECS.filter((s) => s.needsSessionMarker).map((s) => s.agentKey).sort())
  })

  it.each(Object.entries(VENDORS))('%s: not while the marker is answered, and again from the first real prompt', (_vendor, events) => {
    const see = pane()
    for (const ev of events) expect(see(ev)).toBe(false)
    see(prompt(events[0].event_type === 'agent_active' ? events[0].detail : 'user', 'check the build'))
    expect(see(events.at(-1)!)).toBe(true)
  })

  // An opened Antigravity whose first task stayed out (0.2.59): it answers the marker once per message.
  it('the general question Antigravity answers it with, told twice, is none either', () => {
    const answer: Event = { event_type: 'turn_complete', detail: 'assistant', text: '請問需要協助處理什麼任務？' }
    expect(pane(false)(answer)).toBe(true)
    const see = pane()
    for (const ev of [prompt(), answer, answer]) expect(see(ev)).toBe(false)
  })

  it('a prompt that came before any answer to the marker ends its turn too', () => {
    const see = pane()
    see(prompt('user', 'check the build'))
    expect(see(said('assistant'))).toBe(true)
  })

  it('a question box opened in the marker\'s turn still waits for the user', () => {
    expect(pane()({ event_type: 'turn_complete', detail: 'assistant:question' })).toBe(true)
  })

  it('a first task sent to a CLI that never answered the marker, ending on a question, waits for the user', () => {
    const p = { markerOverAt: Date.now() - 5_000 }
    expect(pane(true, p)(said('assistant'))).toBe(true)
    // Only the task's turn: one the log dates before it is the marker's, however late it is read.
    const see = pane(true, p)
    expect(see({ ...said('assistant'), timestamp: new Date(Date.now() - 9_000).toISOString() })).toBe(false)
    expect(see({ ...said('assistant'), timestamp: new Date().toISOString() })).toBe(true)
  })

  it('a task typed while the marker is still being answered does not make that answer the agent\'s', () => {
    const typing = fnBody('async function injectText(')
    const when = typing.match(/if \((own && [^\n]*)\) own\.markerOverAt = enterAt/)![1]
    const sets = new Function('own', 'runningBefore', 'midTurnAtEnter', `return !!(${when})`)
    // Not while it works on the marker; a CLI that never answered it is quiet.
    expect([sets({}, true, true), sets({}, false, true), sets({}, true, false), sets({}, false, false)]).toEqual([false, true, true, true])
    expect(typing.indexOf('const runningBefore')).toBeLessThan(typing.indexOf('terminal.input'))
    const see = pane()
    expect(see({ ...said('assistant'), timestamp: new Date().toISOString() })).toBe(false)
    see(prompt('user', 'check the build'))
    expect(see({ ...said('assistant'), timestamp: new Date().toISOString() })).toBe(true)
  })

  it('what Navide types or pushes into the pane is what sets that, and a new marker clears it', () => {
    expect(fnBody('async function injectText(')).toMatch(/const own = attempt === 1 \? panes[^\n]*\n(?:\s*\/\/[^\n]*\n)*\s*if \(own[^\n]*own\.markerOverAt = enterAt/)
    const pushed = fnBody('async function pushDeliverAgentMessage(')
    expect(pushed.indexOf('own.markerOverAt = Date.now()')).toBeGreaterThan(-1)
    expect(pushed.indexOf('own.markerOverAt = Date.now()')).toBeLessThan(pushed.indexOf('requestAgentPush('))
    expect(fnBody('async function sendSessionMarkerBootstrap(')).toContain('pane.markerOverAt = undefined')
  })

  it('a question the log only tells again is not asked anew, but still stops a pipeline', () => {
    const old = { ...said('assistant'), timestamp: new Date(Date.now() - 3_600_000).toISOString() }
    expect(pane(false)(old)).toBe(false)
    expect(pane(false, { origin: 'pipeline' })(old)).toBe(true)
    const see = pane(false)
    see(said('assistant'))
    expect(see(old)).toBe(true) // nor is one still open taken away by it
  })

  it('a pane with no marker is judged as before', () => {
    expect(pane(false)(said('assistant'))).toBe(true)
  })
})
