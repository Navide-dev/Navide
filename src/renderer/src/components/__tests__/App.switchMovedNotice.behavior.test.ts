// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useNewerConversations } from '../../composables/useNewerConversations'
import { createSwitchConversations } from '../../lib/switchConversations'
import { createSwitchMovedNotice } from '../../lib/switchMovedNotice'

// The real App functions that put a pane on the copy an account switch made.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const text = (n: ts.Node): string => n.getText(ast)

type Pane = { id: string; agentKey: string; workspacePath: string; pinnedSessionId: string; origin: string; accountCopiedFrom?: string; chosenSessionId?: string; sessionDriftNotice?: boolean }

function harness(count = 1, realized = true) {
  const panes = ref<Pane[]>(Array.from({ length: count }, (_, i) => ({
    id: `p${i}`, agentKey: 'claude', workspacePath: '/ws', origin: 'manual', pinnedSessionId: `old${i}`, accountCopiedFrom: `old${i}`, realized,
  })))
  const toast = vi.fn()
  const nothing = (): void => {}
  let answer: (type: string) => unknown = () => null
  const newerSessions = new Map()
  const newerConversations = useNewerConversations({
    pane: (id) => {
      const p = panes.value.find((x) => x.id === id)
      return p ? { id, name: id, workspacePath: '/ws', sessionId: p.pinnedSessionId, realized, ended: false, chosenSessionId: p.chosenSessionId } : null
    },
    paneIds: () => [],
    newer: newerSessions,
    send: async (type) => answer(type) as never,
    setChosen: (id, sessionId) => { panes.value.find((p) => p.id === id)!.chosenSessionId = sessionId },
    settle: (id) => { panes.value.find((p) => p.id === id)!.accountCopiedFrom = undefined },
    free: () => false, restart: async () => undefined, open: async () => true, holder: () => '', notify: nothing,
  })
  const functions = ast.statements.filter((n) => ts.isFunctionDeclaration(n) && ['newerLeftBehind', 'askForCopy', 'paneResumeSessionId', 'noteCopyMoved'].includes(n.name?.text ?? ''))
  const notice = ast.statements.find((n) => ts.isVariableStatement(n) && text(n).startsWith('const switchMovedNotice'))
  const on = ast.statements.find((n) => ts.isExpressionStatement(n) && text(n).startsWith("backend.on('session.detected'")) as ts.ExpressionStatement
  const js = ts.transpileModule(
    `${notice ? text(notice) : ''}\n${functions.map(text).join('\n')}\nconst detected = ${text((on.expression as ts.CallExpression).arguments[1])}`,
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  const scope: Record<string, unknown> = {
    panes, newerConversations, newerSessions, createSwitchMovedNotice, switchConversations: createSwitchConversations(),
    notifyRestore: { toast }, i18n: { global: { t: (key: string, params?: { count?: number; name?: string }) => `${key} ${params?.name ?? params?.count}` } },
    normalizeResumeSessionId: (_agent: string, id: string) => id, migrateTerminalPtyKey: nothing, noteConversation: nothing, syncViews: nothing,
    spawnHistory: ref([]), pipelineLog: nothing, persistPaneSession: nothing, findNewerSessions: async () => {},
    sendQuiet: async (type: string) => answer(type),
    agentPaneName: (p: Pane) => `pane ${p.id}`,
  }
  const app = new Function(...Object.keys(scope), `${js}\nreturn { detected, newerLeftBehind, noteCopyMoved, switchMovedNotice }`)(...Object.values(scope)) as {
    detected: (raw: unknown) => void
    newerLeftBehind: (pane: Pane, automatic?: boolean) => Promise<boolean>
    noteCopyMoved: (pane: Pane, sessionId: string) => void
    switchMovedNotice: { rekey: (from: string, to: string) => void }
  }
  return {
    ...app, panes, toast, newerConversations, newerSessions,
    answers: (by: (type: string) => unknown) => { answer = by },
  }
}

/** What a detached window, or one group, does with each saved pane: App's own code. */
function eagerRestore(h: ReturnType<typeof harness>, answer: unknown): (saved: Record<string, unknown>) => Promise<void> {
  let each: ts.Node | undefined
  const find = (n: ts.Node): void => {
    if (ts.isCallExpression(n) && text(n.expression) === 'toRestore.map' && text(n).includes('await spawnRestoredPane({')) each = n.arguments[0]
    ts.forEachChild(n, find)
  }
  find(ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === 'restoreWorkspacePanes')!)
  const nothing = (): void => {}
  const scope: Record<string, unknown> = {
    panes: h.panes, noteCopyMoved: h.noteCopyMoved, FOLLOW_SWITCH_AGENT: 'claude', workspacePath: '/ws', askForCopy: async () => answer,
    migrateTerminalPtyKey: nothing, normalizeResumeSessionId: (_agent: string, id: string) => id, sessionHomeIdFor: nothing,
    agentSpecs: [], skipFlagFor: nothing, inheritedGroupId: () => 'g', ensureSavedGroup: () => 'g', canResumeSession: async () => true,
    isStale: undefined, isLocalWorkspace: () => true, shouldPreserveMissingSessionOnRestore: () => false, shouldAttemptResume: () => true,
    savedHistoryFile: async () => '', buildResumeCommand: () => 'claude --resume', looksLikeResumeCommand: () => true,
    restoreSpawnPin: async () => undefined, accountFollow: new Set(), followDirSignedIn: false, restorePinGate: nothing, RESTORE_PIN_AGENTS: [],
    restoredPaneIds: [], usedFreshSessionIds: new Set(), claimFreshSessionId: nothing,
    spawnRestoredPane: async (o: { saved: { pane_id: string }; resumeSessionId: string }) => {
      const paneId = `${o.saved.pane_id}-again`
      h.panes.value.push({ id: paneId, agentKey: 'claude', workspacePath: '/ws', origin: 'manual', pinnedSessionId: o.resumeSessionId })
      return { paneId }
    },
  }
  const js = ts.transpileModule(`const each = ${text(each!)}`, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  const run = new Function(...Object.keys(scope), `${js}\nreturn each`)(...Object.values(scope)) as (saved: unknown, i: number) => Promise<void>
  return (saved) => run({ pane_id: 'saved', agent: 'claude', session_id: 'old', copied_from: 'old', ...saved }, 0)
}

const ONE = 'pane.newer.account-moved-one'
const NOTICE = ['pane.newer.account-moved', { type: 'success', duration: 10_000 }] as const

describe('the notice that panes went on in the conversation an account switch copied', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it('is one for all the panes that moved, with their number', () => {
    const h = harness(3)
    for (const i of [0, 1, 2]) h.detected({ pane_id: `p${i}`, session_id: `copy${i}` })
    vi.advanceTimersByTime(10_000)
    expect(h.toast).toHaveBeenCalledExactlyOnceWith(`${NOTICE[0]} 3`, NOTICE[1])
  })

  it('is shown again for those that move later', () => {
    const h = harness(3)
    h.detected({ pane_id: 'p0', session_id: 'copy0' })
    h.detected({ pane_id: 'p1', session_id: 'copy1' })
    vi.advanceTimersByTime(3_600_000)
    h.detected({ pane_id: 'p2', session_id: 'copy2' })
    vi.advanceTimersByTime(10_000)
    expect(h.toast.mock.calls).toEqual([[`${NOTICE[0]} 2`, NOTICE[1]], [`${ONE} pane p2`, NOTICE[1]]])
  })

  it('counts a pane once when the answer and the event both name its copy', async () => {
    const h = harness()
    h.answers(() => ({ exists: true, session_id: 'copy0', newer: false }))
    await h.newerLeftBehind(h.panes.value[0], true)
    h.detected({ pane_id: 'p0', session_id: 'copy0' })
    vi.advanceTimersByTime(10_000)
    expect(h.toast).toHaveBeenCalledExactlyOnceWith(`${ONE} pane p0`, NOTICE[1])
  })

  it('is not shown for a pane no switch copied, nor for one still where it was', () => {
    const h = harness(2)
    h.panes.value[0].accountCopiedFrom = undefined
    h.detected({ pane_id: 'p0', session_id: 'branch' })
    h.detected({ pane_id: 'p1', session_id: 'old1' })
    vi.advanceTimersByTime(60_000)
    expect(h.toast).not.toHaveBeenCalled()
  })

  it('is not shown for a conversation the user picked, named before the pick is answered', async () => {
    const h = harness(1, false)
    const row = (session_id: string) => ({ session_id, last_at: '', messages: 1, current_went_on: false })
    h.newerSessions.set('old0', { pane_id: 'p0', current: row('old0'), newer: [row('copy0')] })
    h.answers((type) => {
      if (type !== 'pane.choose_session') return null
      h.detected({ pane_id: 'p0', session_id: 'copy0' })
      return { ok: true }
    })
    expect(h.newerConversations.offer('p0')).toBe(true)
    await h.newerConversations.choose('p0', 'copy0')
    vi.advanceTimersByTime(60_000)
    expect(h.panes.value[0].pinnedSessionId).toBe('copy0')
    expect(h.toast).not.toHaveBeenCalled()
  })

  it('is not shown for one picked before that the pane moves to later', () => {
    const h = harness()
    h.panes.value[0].chosenSessionId = 'picked'
    h.detected({ pane_id: 'p0', session_id: 'picked' })
    vi.advanceTimersByTime(60_000)
    expect(h.toast).not.toHaveBeenCalled()
  })

  // The window is told by the CLI, not by what was typed: nothing here says how it was sent.
  it.each(['picked from the CLI\'s own menu', 'sent from a chat'])('leaves out a pane started over with a /clear %s', () => {
    const h = harness(2)
    h.detected({ pane_id: 'p0', session_id: 'cleared', started_over: true })
    h.detected({ pane_id: 'p1', session_id: 'copy1' })
    vi.advanceTimersByTime(10_000)
    expect(h.panes.value[0].pinnedSessionId).toBe('cleared')
    expect(h.toast).toHaveBeenCalledExactlyOnceWith(`${ONE} pane p1`, NOTICE[1])
  })

  it('is one for a pane that moves twice, by its own name', () => {
    const h = harness()
    h.detected({ pane_id: 'p0', session_id: 'copy0' })
    h.panes.value[0].accountCopiedFrom = 'copy0'
    h.detected({ pane_id: 'p0', session_id: 'copy0-2' })
    vi.advanceTimersByTime(10_000)
    expect(h.toast).toHaveBeenCalledExactlyOnceWith(`${ONE} pane p0`, NOTICE[1])
  })

  it('leaves out a pane closed before it is shown, and is not shown for none', () => {
    const h = harness(3)
    for (const i of [0, 1]) h.detected({ pane_id: `p${i}`, session_id: `copy${i}` })
    h.panes.value = h.panes.value.filter((p) => p.id !== 'p0')
    vi.advanceTimersByTime(10_000)
    expect(h.toast).toHaveBeenCalledExactlyOnceWith(`${ONE} pane p1`, NOTICE[1])
    h.detected({ pane_id: 'p2', session_id: 'copy2' })
    h.panes.value = []
    vi.advanceTimersByTime(10_000)
    expect(h.toast).toHaveBeenCalledTimes(1)
  })

  it('keeps a pane that is being reopened, under its new id', () => {
    const h = harness()
    h.detected({ pane_id: 'p0', session_id: 'copy0' })
    h.switchMovedNotice.rekey('p0', 'p9')
    h.panes.value[0].id = 'p9'
    vi.advanceTimersByTime(10_000)
    expect(h.toast).toHaveBeenCalledExactlyOnceWith(`${ONE} pane p9`, NOTICE[1])
    // Handed over as the new pane takes the old one's place, not once its CLI is up.
    const swap = source.slice(source.indexOf('useChannels(backend).paneReplaced(opts.replacePaneId, id)'), source.indexOf('panes.value.splice(idx, 1, pane)'))
    expect(swap).toContain('switchMovedNotice.rekey(opts.replacePaneId, id)')
  })

  it('is shown for one a detached window brings back on its copy, once', async () => {
    const h = harness(0)
    await eagerRestore(h, { exists: true, session_id: 'copy', newer: false })({})
    const pane = h.panes.value[0]
    expect([pane.pinnedSessionId, pane.accountCopiedFrom]).toEqual(['copy', undefined])
    vi.advanceTimersByTime(10_000)
    expect(h.toast).toHaveBeenCalledExactlyOnceWith(`${ONE} pane saved-again`, NOTICE[1])
    h.detected({ pane_id: 'saved-again', session_id: 'compacted' })
    vi.advanceTimersByTime(10_000)
    expect(h.toast).toHaveBeenCalledTimes(1)
  })

  it('waits for one a detached window brings back where it was, and is not shown for one picked there', async () => {
    const h = harness(0)
    await eagerRestore(h, { exists: true, session_id: 'old', newer: null })({})
    expect(h.panes.value[0].accountCopiedFrom).toBe('old')
    await eagerRestore(h, { exists: true, session_id: 'copy', newer: false })({ chosen_session: 'copy' })
    await eagerRestore(h, { exists: true, session_id: 'newer', newer: false })({ copied_from: undefined })
    vi.advanceTimersByTime(60_000)
    expect(h.toast).not.toHaveBeenCalled()
  })

  it('counts one that a finished turn puts on its copy too', () => {
    const at = source.indexOf('else if (pane.accountCopiedFrom && pane.accountCopiedFrom === pane.pinnedSessionId')
    const branch = source.slice(at, source.indexOf('adopt()', at))
    expect(branch.indexOf('noteCopyMoved(pane, attributedId)')).toBeGreaterThan(-1)
    expect(branch.indexOf('noteCopyMoved(pane, attributedId)')).toBeLessThan(branch.indexOf('pane.accountCopiedFrom = undefined'))
  })
})
