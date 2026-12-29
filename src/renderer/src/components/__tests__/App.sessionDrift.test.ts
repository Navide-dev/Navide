import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { transformWithEsbuild } from 'vite'
import { describe, expect, it, vi } from 'vitest'

// Reads the source like the other App.*.test.ts files: mounting App starts its
// backend and terminal lifecycles. Which copy is taken is tested in
// backend/tests/test_copied_session_claim.py; this pins where App asks.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end = '\n}\n'): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}
const before = (text: string, first: string, second: string): void => {
  expect(text.indexOf(first), first).toBeGreaterThan(-1)
  expect(text.indexOf(second), second).toBeGreaterThan(text.indexOf(first))
}

const rebuild = block('async function rebuildPaneViaResume(')
const realize = block('async function performRealizeRestoredPane(')
const restore = block('async function restoreWorkspacePanes(')

/** newerLeftBehind and askForCopy as App has them, asking a made-up backend. */
async function look(pane: Record<string, unknown>, answer: unknown, automatic?: boolean, listed: string[] = []) {
  const { code } = await transformWithEsbuild(
    `${block('function askForCopy(')}\n}\n${block('async function newerLeftBehind(')}\n}\nreturn newerLeftBehind`,
    'drift.ts', { loader: 'ts' })
  const sendQuiet = vi.fn(async () => answer)
  const migrate = vi.fn()
  const find = vi.fn(async () => {})
  const note = vi.fn()
  const run = new Function('sendQuiet', 'paneResumeSessionId', 'migrateTerminalPtyKey', 'newerSessions', 'findNewerSessions', 'switchConversations', 'noteCopyMoved', code)(
    sendQuiet, (p: { pinnedSessionId: string }) => p.pinnedSessionId, migrate, new Set(listed), find, { note }, () => {})
  return { newer: await run(pane, automatic), sendQuiet, migrate, find, note }
}
const marked = () => ({ id: 'p', agentKey: 'claude', workspacePath: '/ws', pinnedSessionId: 'old', accountCopiedFrom: 'old' }) as Record<string, unknown>

describe('looking for a newer conversation before a pane is reopened', () => {
  it('asks for a pane that was not copied too, and there takes no answer as no news', async () => {
    const pane = { ...marked(), accountCopiedFrom: undefined } as Record<string, unknown>
    expect((await look(pane, null)).newer).toBe(false)
    expect((await look(pane, null, true)).newer).toBe(false)
    expect(pane.sessionDriftNotice).toBeUndefined()
    expect((await look(pane, { session_id: 'old', newer: true })).newer).toBe(true)
    // A look that failed on the other side is no answer either.
    expect((await look(pane, { session_id: 'old', newer: null })).newer).toBe(true)
    expect(pane.sessionDriftNotice).toBe(true)
    expect((await look({ ...marked(), accountCopiedFrom: undefined }, { session_id: 'old', newer: null })).newer).toBe(false)
    const copied = marked()
    expect((await look(copied, { session_id: 'old', newer: null })).newer).toBe(true)
    expect(copied.sessionDriftNotice).toBe(true)
    expect((await look({ ...pane, pinnedSessionId: '' }, { newer: true })).sendQuiet).not.toHaveBeenCalled()
    const asked = await look(marked(), { exists: true, session_id: 'old', newer: false })
    expect(asked.newer).toBe(false)
    expect(asked.sendQuiet).toHaveBeenCalledWith('agent.session_exists',
      { agent: 'claude', workspace_path: '/ws', session_id: 'old', pane_id: 'p' }, 2500)
  })

  it('notes what was answered, no answer included', async () => {
    expect((await look(marked(), { session_id: 'old', newer: true })).note).toHaveBeenCalledExactlyOnceWith('p', 'old', true)
    expect((await look(marked(), { session_id: 'copy', newer: false })).note).toHaveBeenCalledExactlyOnceWith('p', 'copy', false)
    for (const answer of [null, {}, { session_id: 'old', newer: null }]) {
      expect((await look(marked(), answer, true)).note).toHaveBeenCalledExactlyOnceWith('p', 'old', null)
    }
  })

  it('has the list to pick from before the pane opens, asked for once', async () => {
    expect((await look(marked(), { session_id: 'old', newer: true })).find).toHaveBeenCalledExactlyOnceWith('/ws')
    expect((await look(marked(), { session_id: 'old', newer: true }, false, ['old'])).find).not.toHaveBeenCalled()
    for (const answer of [null, { session_id: 'old', newer: false }, { session_id: 'old', newer: null }]) {
      expect((await look(marked(), answer)).find).not.toHaveBeenCalled()
    }
  })

  it('badges the pane while something newer is left, and no longer', async () => {
    const pane = marked()
    expect((await look(pane, { session_id: 'old', newer: true })).newer).toBe(true)
    expect(pane.sessionDriftNotice).toBe(true)
    expect((await look(pane, { session_id: 'old', newer: false })).newer).toBe(false)
    expect(pane.sessionDriftNotice).toBeUndefined()
  })

  it('never reads no answer as no news: automatic asks again later, the user gets the badge', async () => {
    const automatic = marked()
    expect((await look(automatic, null, true)).newer).toBe(true)
    expect(automatic.sessionDriftNotice).toBeUndefined()
    expect((await look(automatic, { session_id: 'old', newer: false }, true)).newer).toBe(false)
    const asked = marked()
    expect((await look(asked, null)).newer).toBe(true)
    expect(asked.sessionDriftNotice).toBe(true)
    // Nor does that badge hold a quota switch once an answer says nothing is newer.
    expect((await look(asked, { session_id: 'old', newer: false }, true)).newer).toBe(false)
    expect(asked.sessionDriftNotice).toBeUndefined()
  })

  it('holds nothing back for one it goes on in by itself once stopped, and keeps the badge until then', async () => {
    const pane = { ...marked(), accountCopiedFrom: undefined } as Record<string, unknown>
    expect((await look(pane, { session_id: 'old', newer: true, follows: true }, true)).newer).toBe(false)
    expect(pane).toMatchObject({ pinnedSessionId: 'old', sessionDriftNotice: true, followsNewer: true })
    // Asked again, and not certain any more.
    expect((await look(pane, { session_id: 'old', newer: true, follows: false }, true)).newer).toBe(true)
    expect(pane.followsNewer).toBeUndefined()
  })

  it('takes the copy from the answer, whether or not session.detected came first', async () => {
    const pane = { ...marked(), deferredRestore: { saved: { session_id: 'old' } } }
    const { newer, migrate } = await look(pane, { session_id: 'copy', newer: false })
    expect(newer).toBe(false)
    expect(pane).toMatchObject({ pinnedSessionId: 'copy', accountCopiedFrom: undefined, deferredRestore: { saved: { session_id: 'copy' } } })
    expect(migrate).toHaveBeenCalledExactlyOnceWith('old', 'copy')
  })
})

describe('a pane a newer conversation went on without', () => {
  it('is left alone, its CLI running, by a change of account nobody asked for, and reopened badged by everything else', () => {
    before(rebuild, "&& (!opts?.sessionId || opts.sessionId === own)) {", "if (await newerLeftBehind(pane, leaves, stay) && leaves && !(pane.sessionDriftNotice && paneIsDead(paneId))) return pane.sessionDriftNotice ? 'session-drifted' : 'probe-failed'")
    // Before anything about its CLI is touched, and before its session is read.
    before(rebuild, "return pane.sessionDriftNotice ? 'session-drifted' : 'probe-failed'", 'If the CLI is actively working, skip rebuild')
    before(rebuild, "return pane.sessionDriftNotice ? 'session-drifted' : 'probe-failed'", 'let sessionId = (opts?.sessionId !== own && opts?.sessionId) || paneResumeSessionId(pane)')
    expect(rebuild).toContain('if (sessionId === own) revived.sessionDriftNotice = pane.sessionDriftNotice')
  })

  it('is looked for on every change of account, marked or badged or not', () => {
    expect(rebuild).toContain("if (pane.agentKey === 'claude' && (opts?.automatic || opts?.profileId || pane.accountCopiedFrom || pane.sessionDriftNotice)")
    before(rebuild, 'opts?.automatic || opts?.profileId ||', 'if (await newerLeftBehind(pane, leaves, stay) && leaves && ')
  })

  it('counts as automatic only where neither the user nor an agent named the pane', () => {
    for (const start of ['async function flushPtyLostResumes(', 'async function quotaRestartPane(', 'async function retryInterruptedPane(', 'async function remedyPane(']) {
      expect(block(start), start).toContain('automatic: true,')
    }
    expect(block('async function restartAgentPanes(').match(/automatic: true/g)).toHaveLength(2)
    // The menu, the batch rebuild and the tools (one pane's account, named by an agent): never.
    for (const start of ['async function moveAgentPaneAccount(', 'async function rebuildPaneForAgent(', 'async function resumePaneInPlace(', 'async function batchRebuild']) {
      if (appSource.includes(start)) expect(block(start), start).not.toContain('automatic')
    }
    expect(appSource).toContain('@rebuild="rebuildPaneViaResume(p.id, { byUser: true, tellStopped: true })"')
    // Only a change of account takes a running pane on to its newer conversation.
    expect(block('async function rebuildCarrying(')).toContain('forAccount: true,')
    for (const start of ['async function rebuildPaneForAgent(', 'async function rebuildPanesViaResume(', 'async function batchRebuild(', 'async function flushPtyLostResumes(', 'async function retryInterruptedPane(']) {
      expect(block(start), start).not.toContain('forAccount')
    }
  })

  it('opens from its placeholder on the copy, or badged', () => {
    // The session id is read after the look, so a find is what gets opened.
    before(realize, 'await newerLeftBehind(placeholder, false, opts?.named)', 'const sessionId = normalizeResumeSessionId(saved.agent')
    before(realize, 'await newerLeftBehind(placeholder, false, opts?.named)', "if (placeholder.restoring || !deferredPaneStillCurrent(paneId, deferred)) return 'superseded'")
    expect(realize).toContain('launched.accountCopiedFrom ??= placeholder.accountCopiedFrom')
    expect(realize).not.toContain('session-drifted')
    const detected = block("backend.on('session.detected'", '\n})\n')
    expect(detected).toContain('if (pane.deferredRestore) pane.deferredRestore.saved.session_id = sessionId')
    before(detected, 'if (pane.pinnedSessionId !== sessionId) pane.sessionDriftNotice = pane.chosenSessionId = undefined', 'pane.pinnedSessionId = sessionId')
  })

  it('is moved to its copy where a window restores its panes at once, its running CLI with it', () => {
    before(restore, 'await askForCopy(saved.agent, workspacePath, rawSessionId, saved.pane_id)', 'migrateTerminalPtyKey(rawSessionId, copy.session_id)')
    // The placeholder loop above it has the same line: look from this loop's own read on.
    before(restore.slice(restore.indexOf('let rawSessionId = ')), 'saved.session_id = rawSessionId = copy.session_id', 'const sessionId = normalizeResumeSessionId(saved.agent, rawSessionId)')
    expect(restore).toContain('accountCopiedFrom: saved.copied_from || undefined,')
    expect(restore).toContain('sessionDriftNotice: copy?.newer ?? marked,')
    // One broken before panes were marked is asked about too, only without a badge when there is no answer.
    expect(restore).toContain('const copy = rawSessionId && saved.agent === FOLLOW_SWITCH_AGENT\n')
  })

  it('answers a quota switch with a reason that lets the others move', () => {
    const judge = block('async function judgeQuotaPaneReadiness(')
    before(judge, 'if (!pane.accountCopiedFrom) await lookForNewerOnce()',
      "if (pane.accountCopiedFrom ? await copyLeftBehindOnce(pane) : pane.sessionDriftNotice && !follows) return { ready: false, reason: 'session-drifted' }")
  })

  it('has its mark saved, and waited for, before it is reclaimed', () => {
    expect(block('async function saveCopiedMark(')).toContain("await sendQuiet('pane.session_copied'")
    before(block('async function reclaimPanesNow('), 'if (pane.accountCopiedFrom) await saveCopiedMark(pane)', 'if (await reclaimIdlePane(paneId))')
    before(block('async function autoReclaimIdlePane('), 'await saveCopiedMark(pane)', 'await reclaimIdlePane(paneId)')
  })

  it('is kept by an automatic reclaim when someone came to it during that wait', async () => {
    const { code } = await transformWithEsbuild(
      `${block('async function saveCopiedMark(')}\n}\n${block('async function autoReclaimIdlePane(')}\n}\nreturn autoReclaimIdlePane`,
      'reclaim.ts', { loader: 'ts' })
    const run = async (came: Record<string, unknown>, first: Record<string, unknown> = {}) => {
      let candidate: Record<string, unknown> = { focused: false, hasDraft: false, ...first }
      const reclaimIdlePane = vi.fn(async () => true)
      const scope = {
        panes: { value: [marked()] }, paneRefs: {}, RECLAIM_SCREEN_LINES: 10,
        backend: { send: async () => ({ payload: { probe_ok: true, work: [], alive: [] } }) },
        liveWorkHold: () => null, recordDiagnostic: () => {}, describeProcesses: () => '',
        sendQuiet: async () => { candidate = { ...candidate, ...came }; return { ok: true } },
        reclaimCandidate: () => candidate, reclaimIdlePane,
        stageReclaimBlockedBy: (c: { focused: boolean; hasDraft: boolean }) => c.focused ? 'focused' : c.hasDraft ? 'has-draft' : null,
      }
      const reclaimed = await new Function(...Object.keys(scope), code)(...Object.values(scope))('p', 'idle-sweep')
      expect(reclaimIdlePane).toHaveBeenCalledTimes(reclaimed ? 1 : 0)
      return reclaimed
    }
    expect(await run({})).toBe(true)
    expect(await run({ hasDraft: true })).toBe(false)
    expect(await run({ focused: true })).toBe(false)
    // One the sweep takes although it is focused (Settings, resource limits) still goes.
    expect(await run({}, { focused: true })).toBe(true)
    expect(await run({ hasDraft: true }, { focused: true })).toBe(false)
  })

  it('is marked when the user copies it in the pane too, not only when Navide does', () => {
    const sync = block('function syncPaneAccountMismatch(')
    expect(sync).toContain("pane.accountMismatch?.stage === 'confirm' && !accountMismatchInFlight.has(pane.id) && !paneEndedOrFailed(pane.id)")
    before(sync, 'noteSessionCopied(pane, paneResumeSessionId(pane))', 'pane.accountMismatch = undefined')
    expect(block('function noteAccountCopied(')).toContain('if (from) void noteSessionCopied(pane, from)')
  })
})

describe('looking once for a whole workspace', () => {
  async function find(panes: Record<string, unknown>[], answer: unknown) {
    const { code } = await transformWithEsbuild(`${block('async function findNewerSessions(')}\n}\nreturn findNewerSessions`, 'find.ts', { loader: 'ts' })
    const newerSessions = new Map<string, unknown>([['b', 'stale']])
    const sendQuiet = vi.fn(async (..._asked: unknown[]) => answer)
    const newerLooked = new Set<string>()
    const messaging = { hydrateLog: vi.fn() }
    const pipelineLog = vi.fn()
    await new Function('sendQuiet', 'newerSessions', 'newerLooked', 'panes', 'paneResumeSessionId', 'messaging', 'waitsForSessionChoice', 'pipelineLog', code)(
      sendQuiet, newerSessions, newerLooked, { value: panes }, (p: { pinnedSessionId: string }) => p.pinnedSessionId, messaging,
      (id: string) => !!panes.find((p) => p.id === id)?.sessionDriftNotice, pipelineLog)('/ws')
    await Promise.resolve()
    expect([...newerLooked]).toEqual(['/ws'])
    return { newerSessions, sendQuiet, messaging, pipelineLog }
  }
  const pane = (sid: string, more = {}) => ({ id: sid, messagingName: `pane-${sid}`, agentKey: 'claude', workspacePath: '/ws', pinnedSessionId: sid, ...more }) as Record<string, unknown>
  const entry = { pane_id: 'p', current: { session_id: 'a', last_at: '' }, newer: [] }

  it('badges what something newer came from and clears the rest of that workspace', async () => {
    const [a, b, elsewhere] = [pane('a'), pane('b', { sessionDriftNotice: true }), pane('c', { workspacePath: '/x', sessionDriftNotice: true })]
    const { newerSessions, sendQuiet, messaging } = await find([a, b, elsewhere], { panes: [entry], rows: ['kept'] })
    expect([a, b, elsewhere].map((p) => p.sessionDriftNotice)).toEqual([true, undefined, true])
    expect([...newerSessions]).toEqual([['a', entry]])
    expect(sendQuiet.mock.calls).toEqual([
      ['workspace.newer_sessions', { workspace_path: '/ws' }, 5000],
      // What still waits for the pane that waits, and for no other.
      ['agent_msg.log_snapshot', { recipient: 'pane-a', workspace_path: '/ws' }],
    ])
    expect(messaging.hydrateLog).toHaveBeenCalledExactlyOnceWith(['kept'])
  })

  it('changes nothing without an answer', async () => {
    const b = pane('b', { sessionDriftNotice: true })
    expect([...(await find([b], null)).newerSessions]).toEqual([['b', 'stale']])
    expect(b.sessionDriftNotice).toBe(true)
  })

  it('keeps what a pane shows when a file could not be read, and says so once in the log', async () => {
    const [a, b] = [pane('a'), pane('b', { sessionDriftNotice: true })]
    const { newerSessions, pipelineLog } = await find([a, b], { panes: [entry], unreadable: true })
    expect([a, b].map((p) => p.sessionDriftNotice)).toEqual([true, true])
    expect([...newerSessions]).toEqual([['b', 'stale'], ['a', entry]])
    expect(pipelineLog).toHaveBeenCalledOnce()
    expect((await find([pane('b')], { panes: [], unreadable: false })).pipelineLog).not.toHaveBeenCalled()
  })

  it('happens when a window has its panes, and when a conversation is opened by hand or by an agent', () => {
    before(restore, 'sortByIdOrder(panes.value, restoredPaneIds', 'void findNewerSessions(workspacePath)')
    before(block('async function onManualResume('), "await sendQuiet<ProjectPayload>('manual_pane.spawn'", "if (agentKey === 'claude') void findNewerSessions(workspacePath)")
    for (const [name, ws] of [['createRequestedPane', 'parent.workspacePath'], ['createStandaloneRequestedPane', 'workspacePath']]) {
      before(block(`async function ${name}(`), "sendQuiet<ProjectPayload>('manual_pane.spawn'",
        `if (mcpResumeId && req.agentKey === 'claude') void written.then(() => findNewerSessions(${ws}))`)
    }
    expect(appSource).toContain("if (resumeHolder && child?.agentKey === 'claude') void findNewerSessions(child.workspacePath)")
  })

  it('answers for every pane of a quota switch at once, within the time the backend waits', async () => {
    const { code } = await transformWithEsbuild(
      `${appSource.slice(appSource.indexOf('const NEWER_LOOK_KEEP_MS'), appSource.indexOf('/** One look at every open workspace'))}
       ${appSource.match(/^(const RESUME_LOOK_|let resumeLook).*$/gm)?.join('\n') ?? ''}
       ${['function lookForNewerOnce(', 'async function findNewerSessions(', 'async function resumableOnce(', 'async function judgeQuotaPaneReadiness('].map((name) => `${block(name)}\n}\n`).join('')}
       return judgeQuotaPaneReadiness`, 'judge.ts', { loader: 'ts' })
    const many = Array.from({ length: 30 }, (_, i) => pane(`s${i}`, { realized: true, workspacePath: i % 2 ? '/ws' : '/x' }))
    /** Asked one after the other, as useQuotaFailover does; each answer takes all the time it may. */
    const judgeAll = async (found: unknown) => {
      const sendQuiet = vi.fn((_type: string, _asked: unknown, limit = 0) => new Promise((done) => setTimeout(() => done(found), limit)))
      const judge = new Function('sendQuiet', 'newerSessions', 'newerLooked', 'panes', 'paneResumeSessionId', 'messaging',
        'waitsForSessionChoice', 'paneRefs', 'AWAITING_SCREEN_LINES', 'paneParkedOnLimitMenu', 'messagingHoldKey', 'agentSpecs', 'pipelineLog', 'canResumeSession', 'switchHoldsDraft', 'FOLLOW_SWITCH_AGENT', 'quotaFailover', 'paneKeptForUser', 'paneInTurn', 'paneNeverUsed', 'userDialogShown', 'freePickedSession', 'quotaQuestionGoes', 'quotaDraftGoes', 'quotaPaneHold', 'paneOnPaidLimitMenu', code)(
        sendQuiet, new Map(), new Set(), { value: many }, (p: { pinnedSessionId: string }) => p.pinnedSessionId, { hydrateLog: vi.fn() },
        () => false, {}, 5, () => false, () => null, [], () => {}, async () => true, () => false,
        'claude', { paneHeldBack: () => false }, () => null, () => false, () => false, () => false, () => undefined, () => false, () => false, () => null, () => false)
      const reasons: string[] = []
      const all = (async () => { for (const p of many) reasons.push((await judge(p.id, { needsResume: true })).reason) })()
      await vi.advanceTimersByTimeAsync(5000)
      expect(reasons).toHaveLength(30)
      await all
      expect(sendQuiet.mock.calls.map(([type]) => type)).toEqual(['workspace.newer_sessions', 'workspace.newer_sessions'])
      return reasons
    }
    vi.useFakeTimers()
    try {
      // No answer holds nobody back: each goes on to the next check, which no agent here passes.
      expect(new Set(await judgeAll(null))).toEqual(new Set(['not-resumable']))
      const left = await judgeAll({ panes: [{ ...entry, current: { session_id: 's7', last_at: '' } }] })
      expect(left.flatMap((reason, i) => reason === 'session-drifted' ? [i] : [])).toEqual([7])
      // One that goes on in it by itself once stopped is not held back.
      const follows = await judgeAll({ panes: [{ ...entry, current: { session_id: 's7', last_at: '' }, follows: true }] })
      expect(new Set(follows)).toEqual(new Set(['not-resumable']))
    } finally {
      vi.useRealTimers()
    }
  })

  /** `total` panes, the first `copies` on a new copy, judged one after the other as useQuotaFailover does;
   *  with `again`, the first one once more when the look is no longer kept. */
  async function judgeAll(copies: number, answer: (limit: number, asked: { pane_id?: string }) => Promise<unknown>, total = 33, again: boolean | number = false,
    canResume: (sid: string, limit: number) => Promise<boolean | null> = async () => true) {
    const names = ['function askForCopy(', 'async function newerLeftBehind(', 'function lookForNewerOnce(', 'async function findNewerSessions(',
      'function copyLeftBehindOnce(', 'async function resumableOnce(', 'async function judgeQuotaPaneReadiness(']
    const { code } = await transformWithEsbuild(
      `${appSource.slice(appSource.indexOf('const NEWER_LOOK_KEEP_MS'), appSource.indexOf('/** One look at every open workspace'))}
       ${appSource.match(/^const COPIES_LOOK_MAX_MS.*$/m)?.[0] ?? ''}
       ${appSource.match(/^(const RESUME_LOOK_|let resumeLook).*$/gm)?.join('\n') ?? ''}
       ${appSource.match(/^let copies(Look|Next).*$/gm)?.join('\n') ?? ''}
       ${names.filter((name) => appSource.includes(`\n${name}`)).map((name) => `${block(name)}\n}\n`).join('')}
       return judgeQuotaPaneReadiness`, 'judge.ts', { loader: 'ts' })
    const many = Array.from({ length: total }, (_, i) => pane(`s${i}`, { realized: true, ...(i < copies ? { accountCopiedFrom: `s${i}` } : {}) }))
    const sendQuiet = vi.fn((_type: string, asked: { pane_id?: string }, limit = 0) => answer(limit, asked))
    const judge = new Function('sendQuiet', 'newerSessions', 'newerLooked', 'panes', 'paneResumeSessionId', 'messaging', 'waitsForSessionChoice',
      'paneRefs', 'AWAITING_SCREEN_LINES', 'paneParkedOnLimitMenu', 'messagingHoldKey', 'agentSpecs', 'pipelineLog', 'switchConversations',
      'migrateTerminalPtyKey', 'paneCanRebuild', 'canResumeSession', 'switchHoldsDraft', 'FOLLOW_SWITCH_AGENT', 'quotaFailover', 'paneKeptForUser', 'paneInTurn', 'paneNeverUsed', 'userDialogShown', 'freePickedSession', 'quotaQuestionGoes', 'quotaDraftGoes', 'quotaPaneHold', 'paneOnPaidLimitMenu', code)(
      sendQuiet,new Map(), new Set(), { value: many }, (p: { pinnedSessionId: string }) => p.pinnedSessionId, { hydrateLog: vi.fn() }, () => false,
      {}, 5, () => false, () => null, [{ agentKey: 'claude', resumeArgs: () => [] }], () => {}, { note: vi.fn() }, vi.fn(), () => true,
      (_agent: string, _ws: string, sid: string, o?: { timeoutMs?: number }) => canResume(sid, o?.timeoutMs ?? 10_000), () => false,
      'claude', { paneHeldBack: () => false }, () => null, () => false, () => false, () => false, () => undefined, () => false, () => false, () => null, () => false)
    const deadline = Number(readFileSync(resolve(process.cwd(), 'backend/agent_team_backend/quota_failover.py'), 'utf8').match(/^PREPARE_ACK_DEADLINE_S = ([\d.]+)$/m)![1])
    const answers: string[] = []
    vi.useFakeTimers()
    try {
      const all = (async () => { for (const p of many) { const a = await judge(p.id, { needsResume: true, transactionId: 'tx' }); answers.push(a.ready ? 'ready' : a.reason) } })()
      await vi.advanceTimersByTimeAsync((deadline - 5) * 1000)
      expect(answers).toHaveLength(total)
      await all
      if (again) {
        // A number: the same switch asks again that much later, for the pane it left.
        const same = typeof again === 'number'
        await vi.advanceTimersByTimeAsync(same ? again : 15_001)
        const a = await judge(many[0].id, { needsResume: true, ...(same ? { transactionId: 'tx' } : {}) })
        answers.push(a.ready ? 'ready' : a.reason)
      }
    } finally {
      vi.useRealTimers()
    }
    return answers
  }

  it.each([[33, 33], [33, 20], [100, 100], [100, 90]])('of %i panes, keeps back only the %i on a new copy nobody answers for, within the time the backend waits', async (total, copies) => {
    const answers = await judgeAll(copies, (limit) => new Promise((done) => setTimeout(() => done(null), limit)), total)
    expect(answers).toEqual(Array.from({ length: total }, (_, i) => (i < copies ? 'session-drifted' : 'ready')))
  })

  const silent = <T>(limit: number, answer: T) => new Promise<T>((done) => setTimeout(() => done(answer), limit))

  it('of 100 panes, keeps back only the few nobody says can be resumed, and the others go', async () => {
    const unanswered = ['s3', 's40', 's99']
    const answers = await judgeAll(0, async () => ({ newer: false }), 100, false,
      (sid, limit) => unanswered.includes(sid) ? silent(limit, null) : Promise.resolve(true))
    expect(answers).toEqual(Array.from({ length: 100 }, (_, i) => (unanswered.includes(`s${i}`) ? 'resume-unknown' : 'ready')))
  })

  it.each([
    ['nor whether a newer one goes on', (limit: number) => silent(limit, null)],
    ['once they are on their copies', async (_limit: number, { pane_id }: { pane_id?: string }) => ({ session_id: `m-${pane_id}`, newer: false })],
  ])('keeps 100 copied panes back, in time, when nobody says they can be resumed, %s', async (_name, answer) => {
    const answers = await judgeAll(100, answer, 100, false, (_sid, limit) => silent(limit, null))
    expect(answers.filter((a) => a !== 'session-drifted' && a !== 'resume-unknown')).toEqual([])
  })

  it('keeps back only the pane that has no conversation to resume', async () => {
    const answers = await judgeAll(0, async () => ({ newer: false }), 5, false, async (sid) => sid !== 's2')
    expect(answers).toEqual(['ready', 'ready', 'session-drifted', 'ready', 'ready'])
  })

  it('asks again about a pane whose conversation was not there yet', async () => {
    const asked = new Set<string>()
    const answers = await judgeAll(0, async () => ({ newer: false }), 5, false, async (sid) => {
      const again = asked.has(sid)
      asked.add(sid)
      return sid !== 's2' || again
    })
    expect(answers).toEqual(Array(5).fill('ready'))
  })

  it('asks again only about the pane left behind, and lets it follow once it can be resumed', async () => {
    const asked: string[] = []
    const answers = await judgeAll(0, async () => ({ newer: false }), 5, 30_001, async (sid) => {
      asked.push(sid)
      return sid !== 's0' || asked.length > 6 // both looks of the first round find nothing
    })
    expect(answers).toEqual(['session-drifted', 'ready', 'ready', 'ready', 'ready', 'ready'])
    expect(asked.slice(6)).toEqual(['s0'])
  })

  it('starts the next look with the copied panes the last one had no time for', async () => {
    const asked: string[] = []
    let slow = true
    await judgeAll(100, (limit, { pane_id }) => {
      asked.push(pane_id!)
      if (asked.length === 36) setTimeout(() => { slow = false }, limit)
      return slow ? new Promise((done) => setTimeout(() => done(null), limit)) : Promise.resolve({ newer: false })
    }, 100, true)
    expect(asked.slice(0, 36)).toEqual(Array.from({ length: 36 }, (_, i) => `s${i}`))
    expect(asked[36]).toBe('s36')
    expect(new Set(asked).size).toBe(100)
  })

  it('keeps none of 33 copied panes back when the backend answers, one after the other', async () => {
    let free = 0
    const answers = await judgeAll(33, (limit) => new Promise((done) => {
      free = Math.max(free, Date.now()) + 250
      const wait = free - Date.now()
      setTimeout(() => done(wait > limit ? null : { newer: false }), Math.min(limit, wait))
    }))
    expect(new Set(answers)).toEqual(new Set(['ready']))
  })

  it('keeps back only the pane whose question fails, and asks again later', async () => {
    let failed = false
    const answers = await judgeAll(33, async (_limit, asked) => {
      if (failed) return { newer: false }
      failed = true
      throw new Error(`asked for ${asked.pane_id}`)
    }, 33, true)
    expect(answers).toEqual(['session-drifted', ...Array(33).fill('ready')])
  })

  it('only shows what it is told later', () => {
    const found = block("backend.on('session.newer_found'", '\n})\n')
    expect(found).toContain('if (pane) pane.sessionDriftNotice = true')
    for (const act of ['rebuildPane', 'realizeRestoredPane', 'sendQuiet', 'sessionId =']) expect(found).not.toContain(act)
  })
})

describe('what is queued for a pane waits for the pick', () => {
  async function waits(pane: Record<string, unknown>, listed: string[] = [], looked = ['/ws']) {
    const { code } = await transformWithEsbuild(`${block('function waitsForSessionChoice(')}\n}\nreturn waitsForSessionChoice`, 'wait.ts', { loader: 'ts' })
    return new Function('panes', 'paneResumeSessionId', 'newerSessions', 'newerLooked', code)(
      { value: [{ id: 'p', agentKey: 'claude', workspacePath: '/ws', pinnedSessionId: 'a', ...pane }] },
      (p: { pinnedSessionId: string }) => p.pinnedSessionId, new Set(listed), new Set(looked))('p')
  }

  it('only while there is something to pick, or the pane has yet to move to what was picked', async () => {
    expect(await waits({ sessionDriftNotice: true }, ['a'])).toBe(true)
    // Badged while the first look is still on its way: the list may be coming.
    expect(await waits({ sessionDriftNotice: true }, [], [])).toBe(true)
    // Badged because nobody answered: nothing to pick, so nothing to wait for.
    expect(await waits({ sessionDriftNotice: true })).toBe(false)
    // Kept as it is: the badge is gone, and the older one it knows of never badged it.
    expect(await waits({}, ['a'])).toBe(false)
    expect(await waits({ chosenSessionId: 'b' })).toBe(true)
    expect(await waits({ chosenSessionId: 'b', pinnedSessionId: 'b' })).toBe(false)
    expect(await waits({ agentKey: 'codex', sessionDriftNotice: true }, ['a'])).toBe(false)
  })

  it('is told by the rescue watch: the pick, or a pick not taken yet', () => {
    expect(block('function paneRescueInput(')).toContain("sessionWait: !waitsForSessionChoice(pane.id) ? undefined : pane.chosenSessionId ? 'session-not-switched' : 'session-choice',")
  })
})

describe('a conversation picked for a running pane', () => {
  it('is kept over a reload while its CLI runs, and taken once the pane is opened again', () => {
    expect(restore).toContain('chosenSessionId: saved.chosen_session || undefined,')
    expect(restore).toContain('const marked = saved.copied_from === rawSessionId || !!saved.chosen_session')
    before(restore, 'saved.chosen_session = undefined', 'chosenSessionId: saved.chosen_session })')
    // Also when nobody answered in time.
    expect(restore).toContain('const opened = copy || saved.copied_from || saved.chosen_session ? ')
    expect(realize).toContain('if (placeholder.chosenSessionId !== effectiveResumeId) launched.chosenSessionId = placeholder.chosenSessionId')
    // Read before the look: session.detected clears it when the backend moves the pane there.
    before(realize, 'const picked = placeholder.chosenSessionId', 'await newerLeftBehind(placeholder, false, opts?.named)')
    expect(realize).toContain("if (picked === effectiveResumeId) void sendQuiet('pane.choice_taken', {")
    expect(realize).toContain("if (!opts?.liveReattach && placeholder.agentKey === 'claude') {")
  })
})
