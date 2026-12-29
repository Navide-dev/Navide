// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { sessionRunningElsewhere } from '../../lib/paneOpenAnswer'
import { rescueTellDue } from '../../lib/paneRescue'
import { createPaneContinueRegistry } from '../../lib/paneContinueRegistry'
import { createRevivalHolds, spawnOrHandBack } from '../../lib/paneRevival'

// Two panes on one conversation: resuming it in one ends the CLI of the other, so
// Navide must not reopen the ended pane over the running one, over and over.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
function decl(name: string): string {
  const node = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === name)
  if (!node) throw new Error(`${name} not found`)
  return node.getText(ast)
}
const NAMES = ['rebuildPaneViaResume', 'conversationRunner', 'placeholderTwin', 'sessionHolders', 'terminalTwins', 'panesOnCli', 'settleTwinsLeftClosed', 'toastSameConversation']
const js = ts.transpileModule(NAMES.map(decl).join('\n'), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
}).outputText

type Status = 'running' | 'exited' | 'starting' | 'closed'
function harness(status: Record<string, Status>) {
  const panes = {
    value: Object.keys(status).map((id) => ({
      id, realized: status[id] !== 'closed', restoring: false, agentKey: 'claude', agentLabel: 'Claude', workspacePath: '/ws',
      pinnedSessionId: 'sid', sessionOnDisk: true, profileId: 'acct-a', origin: 'manual', customName: id.toUpperCase(),
      preparationStatus: status[id] === 'starting' ? 'starting' : 'ready',
      deferredRestore: status[id] === 'closed' ? { saved: { agent: 'claude', session_id: 'sid' } } : undefined,
    })) as any[],
  }
  // As the backend does: a resume ends the CLI another pane has on that conversation.
  const killedByResume: string[] = []
  const toast = vi.fn()
  const scope: Record<string, unknown> = {
    panes, paneRefs: {}, sessionRunningElsewhere,
    paneIsDead: (id: string) => status[id] !== 'running',
    paneCliEnded: (id: string) => status[id] === 'exited',
    terminalTwins: () => [],
    paneContinues: createPaneContinueRegistry(), armPaneContinue: vi.fn(),
    acp: { owns: () => false }, newerLeftBehind: async () => false, paneStays: () => true, paneAlive: () => true,
    loginPaneRestartable: () => false, rebuildPaneClean: vi.fn(async () => {}), paneBusyForRebuild: () => false,
    notifyRestore: { toast, confirm: vi.fn() }, i18n: { global: { t: (key: string, args?: object) => `${key} ${JSON.stringify(args)}` } },
    paneResumeSessionId: (p: any) => p.pinnedSessionId, normalizeResumeSessionId: (_a: string, id: string) => id,
    paneRescueName: (p: any) => p.customName, toldTwins: new Set<string>(),
    acquirePaneRebuildLock: () => () => {}, rebuildingPanes: new Set<string>(), cancelStalePendingCreate: async () => {},
    pipelineLog: vi.fn(), canResumeSession: async () => true, agentSpecs: [], skipFlagFor: () => '',
    buildResumeCommand: () => 'claude --resume sid', stagesApi: { stages: { value: [] } },
    isPaneMuted: () => false, isPaneFavorite: () => false,
    accountFollow: { has: () => false, remove: vi.fn(), add: vi.fn() }, messagingHoldKey: () => null,
    messaging: { handOverQueue: vi.fn(), unregisterPane: vi.fn(), parkWhileEnding: (_i: string, _h: string, end: () => Promise<void>) => end() },
    revivalHolds: createRevivalHolds(), spawnOrHandBack, onKill: vi.fn(async () => {}),
    spawnPane: vi.fn(async () => {
      for (const [id, s] of Object.entries(status)) if (s === 'running') { status[id] = 'exited'; killedByResume.push(id) }
      status.new = 'running'
      panes.value.push({ id: 'new', realized: true, agentKey: 'claude', pinnedSessionId: 'sid', preparationStatus: 'ready' })
      return 'new'
    }),
    accountSpawnPin: (id: string) => id, FOLLOW_SWITCH_AGENT: 'claude', noteAccountPicked: vi.fn(), followDirSignedIn: () => true,
    rekeyLineage: vi.fn(), tellReopenedOnKey: vi.fn(), setPaneMuted: vi.fn(), setPaneFavorite: vi.fn(), persistPaneFavorite: vi.fn(),
    sendQuiet: vi.fn(async () => null), persistPaneMuted: vi.fn(), paneOrderSwaps: { begin: vi.fn(), end: () => null, cancel: vi.fn() },
    persistPaneOrder: vi.fn(), offerNewerAfterReopen: vi.fn(), switchConversations: { note: vi.fn() }, freePickedSession: () => undefined,
  }
  const fns = new Function(...Object.keys(scope), `${js}\nreturn { ${NAMES.join(', ')} }`)(...Object.values(scope)) as {
    rebuildPaneViaResume: (id: string, opts?: Record<string, unknown>) => Promise<string | undefined>
    placeholderTwin: (id: string) => { id: string } | undefined
    settleTwinsLeftClosed: (ids: string[], open: (id: string) => Promise<void>) => Promise<void>
  }
  return { ...fns, scope, status, killedByResume, toast }
}

/** What each way Navide reopens a pane by itself passes. */
const BY_ITSELF: [string, Record<string, unknown>][] = [
  ['the watch', { reopenReason: 'rescue', forceWhenRunning: true }],
  ['a change of account', { reopenReason: 'account-move', profileId: 'acct-b' }],
  ['a switch away from a spent account', { reopenReason: 'quota-switch', offerContinue: true }],
  ['a backend restart', { reopenReason: 'backend-restart', automatic: true, offerContinue: true }],
]

describe('a pane whose CLI ended while another pane runs its conversation', () => {
  it.each(BY_ITSELF)('is not reopened over it by %s', async (_what, opts) => {
    const h = harness({ a: 'running', b: 'exited' })
    expect(await h.rebuildPaneViaResume('b', opts)).toBe('open-elsewhere')
    expect(h.status.a).toBe('running')
    expect(h.scope.onKill).not.toHaveBeenCalled()
    expect(h.scope.spawnPane).not.toHaveBeenCalled()
    expect(h.toast).not.toHaveBeenCalled()
  })

  it.each(BY_ITSELF)('is reopened by %s when the other has ended too', async (_what, opts) => {
    const h = harness({ a: 'exited', b: 'exited' })
    expect(await h.rebuildPaneViaResume('b', opts)).toBeUndefined()
    // Then the first one stays, rather than taking the conversation back.
    expect(await h.rebuildPaneViaResume('a', opts)).toBe('open-elsewhere')
    expect(h.status.new).toBe('running')
    expect(h.killedByResume).toEqual([])
  })

  it('waits for one that is still coming up', async () => {
    const h = harness({ a: 'starting', b: 'exited' })
    expect(await h.rebuildPaneViaResume('b', { reopenReason: 'rescue' })).toBe('open-elsewhere')
  })

  it.each([
    ['asked for it', { byUser: true }],
    ['picked an account for it', { reopenReason: 'account-pick', profileId: 'acct-b' }],
  ])('is reopened as before when the user %s', async (_what, opts) => {
    expect(await harness({ a: 'running', b: 'exited' }).rebuildPaneViaResume('b', opts)).toBeUndefined()
  })

  it('still moves a running pane to another account', async () => {
    expect(await harness({ a: 'running', b: 'running' }).rebuildPaneViaResume('b', { reopenReason: 'account-move', profileId: 'acct-b' })).toBeUndefined()
  })

  it('is left alone when another conversation runs beside it', async () => {
    const h = harness({ a: 'running', b: 'exited' })
    ;(h.scope.panes as any).value[0].pinnedSessionId = 'other'
    expect(await h.rebuildPaneViaResume('b', { reopenReason: 'rescue' })).toBeUndefined()
  })
})

describe('two closed panes on one conversation restored together', () => {
  it('leaves the second closed and says so once', async () => {
    const h = harness({ a: 'running', b: 'closed' })
    expect(h.placeholderTwin('b')?.id).toBe('a')
    const open = vi.fn(async () => {})
    await h.settleTwinsLeftClosed(['b'], open)
    await h.settleTwinsLeftClosed(['b'], open)
    expect(open).not.toHaveBeenCalled()
    expect(h.toast.mock.calls.map(([text]) => text)).toEqual(['restore.same-conversation {"a":"A","b":"B"}'])
  })

  it.each(['exited', 'closed'] as const)('opens the second when the first did not come up (%s)', async (first) => {
    const h = harness({ a: first, b: 'closed' })
    const open = vi.fn(async () => {})
    await h.settleTwinsLeftClosed(['b'], open)
    expect(open).toHaveBeenCalledExactlyOnceWith('b')
    expect(h.toast).not.toHaveBeenCalled()
  })

  it('asks only where the conversation is resumed, not where all start afresh', () => {
    expect(decl('advanceRestoreSession')).toContain("decision === 'resume' && !!placeholderTwin(paneId)")
    expect(decl('performRealizeRestoredPane')).toContain("opts?.batch && session?.decision !== 'fresh' && !!conversationRunner(")
  })
})

describe('the notice about the pair', () => {
  // `who`/`what` as sweepPanesForRescue works them out: by conversation, not by pane.
  const sweep = decl('sweepPanesForRescue')
  it('is keyed by the conversation, so the second pane does not tell it again', () => {
    expect(sweep).toContain("row.needsUser.includes('open-elsewhere')")
    expect(sweep).toContain('rescueTellDue(rescueTold, who, what, now)')
    const told = new Map<string, { finding: string; at: number }>()
    expect(rescueTellDue(told, '/ws\u0000claude:sid', 'open-elsewhere', 0)).toBe(true)
    expect(rescueTellDue(told, '/ws\u0000claude:sid', 'open-elsewhere', 60_000)).toBe(false)
  })
})
