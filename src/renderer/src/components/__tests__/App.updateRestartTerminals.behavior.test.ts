// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import { TERMINAL_AGENT_KEY } from '../../composables/useAgentMessaging'
import { progress, useProgressIsland } from '../../composables/useProgressIsland'
import { sessionHeldElsewhere, WakeClaims } from '../../lib/paneOpenAnswer'
import { opensOnlyOnRequest, pendingRestorePaneIds, updateRestartPendingIds, wasLiveAtLastLaunch } from '../../lib/resumeBehavior'
import { shouldAttemptResume } from '../../lib/sessionHeal'
import * as restart from '../../lib/updateRestart'
import * as queue from '../../lib/updateRestartQueue'
import { AGENT_SPECS, RESTORE_PIN_AGENTS } from '../../platform/plugin-shell/agents'
import { buildResumeCommand, normalizeResumeSessionId, shouldPreserveMissingSessionOnRestore, shouldWarnMissingResume } from '../../platform/plugin-shell/lib/resume-command'

// A terminal open when an update restarted the app stays on "Click to resume":
// it has no conversation to reopen, and its command is not run again unasked.
// It was counted as a pane that did not come back ("5/6 panes back", "its
// conversation could not be reopened"). The real App functions run here; only
// the CLI itself is not started.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const NAMES = ['restoreAfterUpdate', 'resumeAfterUpdate', 'updateRestartSettleOf', 'restoreOpensOnlyOnRequest', 'performRealizeRestoredPane', 'looksLikeResumeCommand']

const island = useProgressIsland()
const clearIsland = (): void => { for (const job of [...island.jobs.value]) island.dismiss(job.id) }

const LAUNCH = 'launch-before-the-update'

interface Saved { name: string; agent: string; session?: string; onDisk?: boolean; ssh?: boolean; command?: string; notOpen?: boolean }
const claude = (name: string, onDisk = true): Saved => ({ name, agent: 'claude', session: `${name}-session`, onDisk })
const terminal = (name: string, command = '/bin/zsh'): Saved => ({ name, agent: 'terminal', command })
const ssh = (name: string): Saved => ({ name, agent: 'terminal', ssh: true })

/** Not open when the app closed: still on "Click to resume" since an earlier launch. */
const notOpen = (pane: Saved): Saved => ({ ...pane, notOpen: true })

/** The first launch after the update, with these panes open when it closed. */
async function relaunch(saved: Saved[], statusbar: boolean, previousLaunch: unknown = LAUNCH) {
  const batch = { workspacePath: '/w', usedFreshSessionIds: new Set() }
  const panes = {
    value: saved.map((s): Record<string, unknown> => ({
      id: s.name, messagingName: s.name, agentKey: s.agent, realized: false, workspacePath: '/w',
      deferredRestore: {
        workspacePath: '/w', batch,
        saved: { pane_id: s.name, agent: s.agent, session_id: s.session ?? '', command: s.command ?? '', last_live_launch: s.notOpen ? 'an-earlier-launch' : LAUNCH, ...(s.ssh ? { remote: { kind: 'ssh' } } : {}) },
      },
    })),
  }
  const started: string[] = []
  const reports: Record<string, unknown>[] = []
  const toasts: { text: string; type?: string; duration?: number }[] = []
  const realizedPaneIds = new Map<string, string>()
  const scope: Record<string, unknown> = {
    ...restart, ...queue,
    panes, realizedPaneIds, TERMINAL_AGENT_KEY, progress, i18n,
    agentSpecs: AGENT_SPECS, RESTORE_PIN_AGENTS,
    opensOnlyOnRequest, pendingRestorePaneIds, updateRestartPendingIds, wasLiveAtLastLaunch,
    sessionHeldElsewhere, wakeClaims: new WakeClaims(), shouldAttemptResume, buildResumeCommand, normalizeResumeSessionId,
    shouldPreserveMissingSessionOnRestore, shouldWarnMissingResume,
    PREVIOUS_LAUNCH_ID_SETTING_KEY: 'previous', settingsGet: () => previousLaunch,
    revealInvisibleText: (text: string) => text,
    normWs: (path: string) => path, currentWorkspace: { value: '/w' }, wsDisplayName: () => 'w', isLocalWorkspace: () => true,
    diagLog: () => {}, terminalPort: {}, pipelineLog: () => {}, recordDiagnostic: () => {}, syncViews: () => {},
    scheduledRestoreIds: new Set(),
    updateRestartSlots: queue.createPriorityGate(() => 2),
    realizeRestoredPane: (id: string, asBatch: boolean, opts: object) => app.performRealizeRestoredPane(id, asBatch, opts),
    // Whether the saved conversation is still on disk.
    canResumeSession: async (_agent: string, _ws: string, session: string) => saved.find((s) => s.session && s.session === session)?.onDisk === true,
    spawnRestoredPane: async ({ replacePaneId: id }: { replacePaneId: string }) => {
      started.push(id)
      const newId = `${id}-live`
      panes.value = panes.value.map((p) => p.id === id ? { ...p, id: newId, realized: true, deferredRestore: undefined } : p)
      paneRefs[newId] = { status: 'running', resumeSpawnedAt: 0 }
      realizedPaneIds.set(id, newId)
      return { paneId: newId }
    },
    sendQuiet: async (type: string, payload: Record<string, unknown>) => {
      if (type === 'app.update_restart.outcome' && !payload.pending) reports.push(payload)
      return true
    },
    shellLayout: { value: { chrome: { statusbar } } },
    // The restore's own "session unavailable" toast is not the report.
    notifyRestore: { toast: (text: string, opts: { key?: string; type?: string; duration?: number }) => { if (opts.key === 'update-restart:/w') toasts.push({ text, type: opts.type, duration: opts.duration }) } },
    toastForPane: () => {},
    heldStarts: { state: () => undefined }, paneCliSignalAt: () => 0, pushReadyPanes: new Set(),
    waitForPanePrepSettled: async () => {},
    waitUntil: async (check: () => boolean) => check(),
    continueAfterUpdate: async () => {},
    sessionHolders: () => [], conversationRunner: () => undefined, newerLeftBehind: async () => {},
    workspaceRestoreSession: () => ({}), restoreSessionDecision: async () => 'resume', explicitRestoreDecision: () => 'resume',
    deferredPaneStillCurrent: () => true, skipFlagFor: () => '', savedHistoryFile: async () => '',
    supportsGhostReconnect: () => false, stripDeadOpencodeAutoFlag: (_agent: string, command: string) => command, stripPinnedSessionId: (command: string) => command,
    claimFreshSessionId: () => undefined,
    releaseSpentPinOnRestore: () => false, restoreSpawnPin: async () => undefined, restorePinGate: () => ({}),
    followDirSignedIn: () => false, accountFollow: { has: () => false },
    paneOrderSwaps: { begin: () => {}, end: () => null, cancel: () => {} },
    minimizedPanes: { value: new Set() }, persistPaneMinimized: () => {},
    isPaneMuted: () => false, setPaneMuted: () => {}, persistPaneMuted: () => {},
    isPaneFavorite: () => false, setPaneFavorite: () => {}, persistPaneFavorite: () => {},
    onPaneFirstOutput: () => {}, offerNewerAfterReopen: async () => {},
    window: { setTimeout: () => 0 },
  }
  const paneRefs: Record<string, unknown> = {}
  scope.paneRefs = paneRefs
  const picked = ast.statements.filter((n): n is ts.FunctionDeclaration => ts.isFunctionDeclaration(n) && NAMES.includes(n.name?.text ?? ''))
  const names = picked.map((n) => n.name!.text)
  expect([...names].sort()).toEqual([...NAMES].sort())
  const js = ts.transpileModule(picked.map((n) => n.getText(ast)).join('\n'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  const app = new Function(...Object.keys(scope), `${js}\nreturn { ${names.join(',')} }`)(...Object.values(scope)) as {
    restoreAfterUpdate: (session: object) => Promise<void>
    performRealizeRestoredPane: (id: string, batch: boolean, opts: object) => Promise<string>
  }
  await app.restoreAfterUpdate({ workspacePath: '/w' })
  await vi.waitFor(() => expect(reports).toHaveLength(1))
  await new Promise((done) => setTimeout(done, 0))
  return {
    started: started.sort(),
    waiting: panes.value.filter((p) => !p.realized).map((p) => p.id),
    report: reports[0],
    island: island.jobs.value.map(({ status, summary, details, total }) => ({ status, summary, details, total })),
    toasts,
  }
}

beforeEach(() => {
  i18n.global.locale.value = 'en-US'
  clearIsland()
})

describe('terminals after an update restart', () => {
  it('leaves a workspace of terminals alone, with nothing to report', async () => {
    const panes = [terminal('sh1'), terminal('sh2', 'npm run deploy')]
    const expected = {
      started: [], waiting: ['sh1', 'sh2'],
      report: { workspace_path: '/w', resumed: [], failed: [], left_closed: ['sh1', 'sh2'], not_open: [] },
      island: [], toasts: [],
    }
    expect(await relaunch(panes, true)).toEqual(expected)
    expect(await relaunch(panes, false)).toEqual(expected)
  })

  it('counts only the conversations when they all came back beside a terminal', async () => {
    const panes = [claude('a'), terminal('sh'), claude('b')]
    const expected = {
      started: ['a', 'b'], waiting: ['sh'],
      report: { workspace_path: '/w', resumed: ['a', 'b'], failed: [], left_closed: ['sh'], not_open: [] },
    }
    expect(await relaunch(panes, true)).toEqual({
      ...expected, toasts: [], island: [{ status: 'done', summary: '2/2 panes back', details: [], total: 2 }],
    })
    clearIsland()
    expect(await relaunch(panes, false)).toMatchObject({
      ...expected, toasts: [{ text: '2/2 panes back', type: 'success', duration: undefined }],
    })
  })

  it('still warns about a conversation that did not come back, and only about it', async () => {
    const panes = [claude('a'), claude('gone', false), terminal('sh')]
    const line = 'gone: its conversation could not be reopened'
    const expected = {
      started: ['a'], waiting: ['gone', 'sh'],
      report: { workspace_path: '/w', resumed: ['a'], failed: [{ name: 'gone', reason: 'fresh' }], left_closed: ['sh'], not_open: [] },
    }
    expect(await relaunch(panes, true)).toEqual({
      ...expected, toasts: [], island: [{ status: 'failed', summary: '1/2 panes back', details: [line], total: 2 }],
    })
    clearIsland()
    expect(await relaunch(panes, false)).toMatchObject({
      ...expected, toasts: [{ text: `1/2 panes back\n• ${line}`, type: 'info', duration: 0 }],
    })
  })

  it('names the panes that were not open apart from a conversation that did not come back', async () => {
    const panes = [claude('a'), claude('gone', false), notOpen(claude('idle')), notOpen(claude('lost', false)), notOpen(terminal('sh'))]
    expect(await relaunch(panes, true)).toEqual({
      started: ['a'], waiting: ['gone', 'idle', 'lost', 'sh'],
      report: {
        workspace_path: '/w', resumed: ['a'], failed: [{ name: 'gone', reason: 'fresh' }], left_closed: [], not_open: ['idle', 'lost', 'sh'],
      },
      island: [{ status: 'failed', summary: '1/2 panes back', details: ['gone: its conversation could not be reopened'], total: 2 }],
      toasts: [],
    })
  })

  it('calls no pane "not open" when the last launch is not known', async () => {
    // Nothing tells then which ones were open: the chat's report must not hide them.
    expect((await relaunch([claude('a'), notOpen(claude('idle'))], true, '')).report).toEqual({
      workspace_path: '/w', resumed: [], failed: [], left_closed: [], not_open: [],
    })
  })

  it('reports an SSH pane as before: to be opened by hand', async () => {
    const got = await relaunch([claude('a'), ssh('server')], true)
    expect(got.started).toEqual(['a'])
    expect(got.report).toMatchObject({ resumed: ['a'], failed: [{ name: 'server', reason: 'manual' }] })
    expect(got.island).toEqual([{ status: 'failed', summary: '1/2 panes back', details: ['server: needs to be opened by hand'], total: 1 }])
  })
})
