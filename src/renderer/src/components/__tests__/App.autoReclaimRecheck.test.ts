import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { transformWithEsbuild } from 'vite'
import { useAgentMessaging, _resetMessagingForTest } from '../../composables/useAgentMessaging'
import {
  RECLAIM_NOW_THRESHOLD_MS,
  RECLAIM_SCREEN_LINES,
  autoReclaimBlockedBy,
  describeProcesses,
  focusedReclaimBlockedBy,
  heldIdleMs,
  idleReclaimDisabled,
  idleReclaimThresholdMs,
  liveWorkHold,
  reclaimBlockedBy,
  type ReclaimCandidate,
  type ReclaimProbe,
} from '../../lib/idleReclaim'

// A pane is judged, then the backend is asked what its CLI still runs, then the
// CLI ends. The user may click into the pane or start typing while the backend
// answers: the text would be gone. The functions are lifted out of App.vue and
// run against stubs; the decisions are the real lib/idleReclaim.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(startMarker: string, endMarker: string): string {
  const start = appSource.indexOf(startMarker)
  expect(start, `${startMarker} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf(endMarker, start + startMarker.length)
  expect(end, `${endMarker} should exist after ${startMarker}`).toBeGreaterThan(-1)
  return appSource.slice(start, end)
}

const source = [
  block('function withOldDraft(', '\n/** Why the timed sweep keeps each pane'),
  block('async function autoReclaimIdlePane(', '\n/** Kill one idle pane'),
  block('async function sweepIdlePanes(', '\n/** Panes the user could reclaim'),
  block('async function reclaimPanesNow(', '\n/** How long the auto-reclaim notice'),
  block('async function autoReclaimPanes(', '\n/** The reclaimable count per workspace'),
].join('\n')

const HOUR = 3_600_000

interface Setup {
  /** Runs while the backend is being asked about pane a. */
  whileAsking?: (state: Partial<ReclaimCandidate>) => void
  state?: Partial<ReclaimCandidate>
  /** What the window tracked the user typing, never sent. */
  tracked?: string
  /** The sweep's retrospective turn ran first. */
  retro?: boolean
  /** Messages on the pane once it is a card: they came in while its CLI ended. */
  cameIn?: number
  /** What the backend says about the pane, besides that nothing runs in it. */
  probe?: Partial<ReclaimProbe>
  /** The user's own idle time for the timed sweep. */
  idleMinutes?: string
  /** When the pane and another one last wrote to each other. */
  lastTalkAt?: number | null
}

async function load({
  whileAsking, state = {}, tracked = '', retro = false, cameIn = 0, probe = {}, idleMinutes = '30', lastTalkAt = null,
}: Setup) {
  const { code } = await transformWithEsbuild(
    `${source}\nreturn { sweepIdlePanes, autoReclaimPanes, reclaimPanesNow }`, 'AppAutoReclaimRecheck.ts', { loader: 'ts' },
  )
  const pane = { id: 'a', name: 'pane a', workspacePath: '/tmp/ws' }
  const candidate = {
    realized: true, restoring: false, focused: false, resumeSessionId: 'sess', rebuilding: false, loopActive: false,
    preparationStatus: 'ready', injectionStatus: 'sent', spawnReportPending: false, hasRef: true, displayStatus: 'idle',
    turnInFlight: false, hasDraft: false, lastTouchedAt: Date.now() - 9 * HOUR, managerRouting: false,
    globalManagerRouting: false, stageWatched: false, hasQueuedMessages: false, ...state,
  } as ReclaimCandidate
  const killed: string[] = []
  const sent: string[] = []
  const told: unknown[] = []
  const deps: Record<string, unknown> = {
    panes: { value: [pane] },
    paneRefs: { a: { draftText: () => tracked } },
    reclaimCandidate: () => ({ ...candidate }),
    // The four-hour rule, without the screen: only `keepOld` holds this one.
    paneDraftHeldForReclaim: (_pane: unknown, keepOld = false) => keepOld,
    backend: {
      send: vi.fn(async (type: string, payload: unknown) => {
        sent.push(type)
        if (type === 'pane.idle_reclaimed') told.push(payload)
        if (type === 'pane.reclaim_probe') {
          whileAsking?.(candidate)
          return { payload: { probe_ok: true, work: [], alive: [], work_count: 0, alive_count: 0, ...probe } }
        }
        return undefined
      }),
    },
    reclaimIdlePane: async (id: string) => { killed.push(id); return true },
    messaging: { queuedCountFor: () => cameIn, lastTalkAt: () => lastTalkAt },
    useChannels: () => ({ bindingFor: () => null }),
    recordDiagnostic: vi.fn(),
    paneNotifyLabel: (p: { name: string }) => p.name,
    noteAutoReclaimSkip: vi.fn(),
    pipelineLog: vi.fn(),
    notifyRestore: { toast: vi.fn() },
    i18n: { global: { t: (key: string) => key } },
    AUTO_RECLAIM_TOAST_MS: 1,
    RECLAIM_NOW_THRESHOLD_MS, RECLAIM_SCREEN_LINES,
    autoReclaimBlockedBy, describeProcesses, focusedReclaimBlockedBy, heldIdleMs, idleReclaimDisabled, idleReclaimThresholdMs,
    liveWorkHold, reclaimBlockedBy,
    retroBeforeReclaim: async () => retro,
    reclaimableNowIds: { value: ['a'] },
    autoReclaimAllOn: () => true,
    idleReclaimEnabled: { value: true },
    idleReclaimMinutes: { value: idleMinutes },
    focusedReclaimHours: { value: 0 },
    idleSweepOffLogged: false,
    idleSweepLoadedAt: 0,
    idleSweepHeldAfterLoad: () => false,
    idleSweepDue: () => ['a'],
    idleSweepSkips: { forget: vi.fn() },
  }
  const api = new Function(...Object.keys(deps), code)(...Object.values(deps)) as {
    sweepIdlePanes: () => Promise<void>
    autoReclaimPanes: (ids: string[], minutes: number, reason?: string) => Promise<{
      names: string[]; skipped: { paneId: string; name: string; reason: string }[]
    }>
    reclaimPanesNow: () => Promise<number>
  }
  return { api, killed, sent, told }
}

const CHANGES: [string, Partial<ReclaimCandidate>, string][] = [
  ['starts typing', { hasDraft: true }, 'has-draft'],
  ['clicks into it', { focused: true }, 'focused'],
  ['is overtaken by a message coming in', { hasQueuedMessages: true }, 'has-queued-messages'],
]

describe('the last look before an automatic reclaim ends a CLI', () => {
  it.each(CHANGES)('keeps the pane when the user %s while the backend is asked', async (_what, change, reason) => {
    const limit = await load({ whileAsking: (s) => Object.assign(s, change) })
    expect(await limit.api.autoReclaimPanes(['a'], 10, 'limit')).toEqual({
      names: [], skipped: [{ paneId: 'a', name: 'pane a', reason }],
    })
    expect(limit.killed).toEqual([])

    for (const retro of [false, true]) {
      const sweep = await load({ whileAsking: (s) => Object.assign(s, change), retro })
      await sweep.api.sweepIdlePanes()
      expect(sweep.killed).toEqual([])
      expect(sweep.sent).not.toContain('pane.idle_reclaimed')
    }
  })

  it('reclaims a pane nothing happened to', async () => {
    const limit = await load({})
    expect((await limit.api.autoReclaimPanes(['a'], 10, 'limit')).names).toEqual(['pane a'])
    expect(limit.killed).toEqual(['a'])
    const sweep = await load({})
    await sweep.api.sweepIdlePanes()
    expect(sweep.killed).toEqual(['a'])
  })
})

describe('a pane that wrote with another one lately', () => {
  it('is left by the timed sweep for half an hour, whatever shorter time the user set', async () => {
    for (const [minutes, killed] of [[20, []], [31, ['a']]] as const) {
      const at = Date.now() - minutes * 60_000
      const sweep = await load({ idleMinutes: '10', lastTalkAt: at, state: { lastTouchedAt: at } })
      await sweep.api.sweepIdlePanes()
      expect(sweep.killed).toEqual(killed)
    }
  })
})

describe('a pane waiting on another pane\'s answer', () => {
  const waiting = { awaiting_reply: true }
  const kept = { names: [], skipped: [{ paneId: 'a', name: 'pane a', reason: 'awaiting-reply' }] }

  it('is kept by a round while memory is normal, and taken while it is short', async () => {
    for (const reason of ['limit', 'pressure']) {
      const normal = await load({ probe: { ...waiting, memory_short: false } })
      expect(await normal.api.autoReclaimPanes(['a'], 10, reason)).toEqual(kept)
      expect(normal.killed).toEqual([])
      const short = await load({ probe: { ...waiting, memory_short: true } })
      expect((await short.api.autoReclaimPanes(['a'], 10, reason)).names).toEqual(['pane a'])
      expect(short.told).toEqual([{ pane_id: 'a', name: 'pane a', reason }])
    }
  })

  it('is kept by the timed sweep, and taken when the user asks from a chat', async () => {
    for (const memory_short of [false, true]) {
      const sweep = await load({ probe: { ...waiting, memory_short } })
      await sweep.api.sweepIdlePanes()
      expect(sweep.killed).toEqual([])
      const chat = await load({ probe: { ...waiting, memory_short } })
      expect((await chat.api.autoReclaimPanes(['a'], 10, 'chat:telegram')).names).toEqual(['pane a'])
      expect(chat.told).toEqual([])
    }
  })
})

describe('who may open a reclaimed pane for its message', () => {
  it('the backend is told about the timed sweep, never about a reclaim the user asked for', async () => {
    const sweep = await load({})
    await sweep.api.sweepIdlePanes()
    expect(sweep.sent).toContain('pane.idle_reclaimed')
    const user = await load({})
    expect(await user.api.reclaimPanesNow()).toBe(1)
    expect(user.killed).toEqual(['a'])
    expect(user.sent).not.toContain('pane.idle_reclaimed')
  })

  it('and about each pane a round took, as soon as it went, not about another request', async () => {
    for (const reason of ['limit', 'pressure']) {
      const round = await load({})
      await round.api.autoReclaimPanes(['a'], 10, reason)
      expect(round.told).toEqual([{ pane_id: 'a', name: 'pane a', reason }])
    }
    const asked = await load({})
    await asked.api.autoReclaimPanes(['a'], 10, 'now')
    expect(asked.killed).toEqual(['a'])
    expect(asked.told).toEqual([])
  })
})

describe('a message that comes in while an automatic reclaim ends the CLI', () => {
  it('is on the card, and the backend is told so it may open it', async () => {
    const sweep = await load({ cameIn: 1 })
    await sweep.api.sweepIdlePanes()
    expect(sweep.told).toMatchObject([{ pane_id: 'a', waiting: true }])
    const round = await load({ cameIn: 1 })
    await round.api.autoReclaimPanes(['a'], 10, 'limit')
    expect(round.told).toMatchObject([{ pane_id: 'a', reason: 'limit', waiting: true }])
  })

  // The real queue: reclaimIdlePane itself, with the rest of the window stubbed.
  async function reclaim(leaves = false) {
    _resetMessagingForTest()
    const m = useAgentMessaging()
    const typed: string[] = []
    m.configureMessaging({
      now: () => 1_000_000,
      deliver: async (paneId, text) => { typed.push(`${paneId}: ${text}`); return true },
      isPaneIdle: () => true,
    })
    m.registerPane('boss', 'claude', 'boss')
    m.registerPane('a', 'claude', 'card')
    const pane = { id: 'a', messagingName: 'card', workspacePath: '/tmp/ws', realized: true }
    const panes = { value: [pane] }
    const sent: ReturnType<typeof m.sendMessage>[] = []
    const deps: Record<string, unknown> = {
      panes, messaging: m,
      projectPaneFromActive: () => ({}),
      spawnHistory: { value: [] },
      issueHandoffs: { value: new Map() },
      persistedMessagingName: () => undefined,
      isLocalWorkspace: () => false,
      syncViews: vi.fn(),
      registerPaneMessaging: (p: { id: string }, name: string) => { m.registerPane(p.id, 'claude', name) },
      onKill: async (id: string) => {
        sent.push(m.sendMessage('boss', 'card', 'while ending'))
        m.pump()
        await new Promise((r) => setTimeout(r, 0))
        if (leaves) panes.value = []
        m.unregisterPane(id)
      },
    }
    const { code } = await transformWithEsbuild(
      `${block('async function reclaimIdlePane(', '\n/** Reclaim the panes of a stage')}\nreturn reclaimIdlePane`,
      'AppReclaimIdlePane.ts', { loader: 'ts' },
    )
    const run = new Function(...Object.keys(deps), code)(...Object.values(deps)) as (id: string) => Promise<boolean>
    const ok = await run('a')
    return { ok, during: sent[0], m, typed }
  }

  it('waits on the card, whoever reclaimed the pane, and is never typed into the CLI that ends', async () => {
    const r = await reclaim()
    expect(r.ok).toBe(true)
    expect(r.during.status).toBe('queued')
    expect(r.m.queuedCountFor('a')).toBe(1)
    expect(r.typed).toEqual([])
  })

  it('fails as before when the pane left while its CLI was ending', async () => {
    const r = await reclaim(true)
    expect(r.ok).toBe(false)
    expect([r.during.status, r.during.reason?.key]).toEqual(['failed', 'pane-closed'])
  })
})

describe('a line typed long ago and never sent', () => {
  it('keeps the pane from the limit and the timed sweep, not from memory pressure', async () => {
    const limit = await load({ tracked: 'half a line' })
    expect((await limit.api.autoReclaimPanes(['a'], 10, 'limit')).skipped).toEqual([
      { paneId: 'a', name: 'pane a', reason: 'has-draft' },
    ])
    const sweep = await load({ tracked: 'half a line' })
    await sweep.api.sweepIdlePanes()
    expect([...limit.killed, ...sweep.killed]).toEqual([])
    const pressure = await load({ tracked: 'half a line' })
    expect((await pressure.api.autoReclaimPanes(['a'], 10, 'pressure')).names).toEqual(['pane a'])
  })

  it('is asked of the windows by the reason the backend gives', () => {
    const list = block("registerCommand('ui.pane.autoReclaimCandidates'", "registerCommand('ui.pane.autoReclaim',")
    expect(list).toContain("?.reason === 'limit'")
    expect(list).toContain('withOldDraft(p, reclaimCandidate(p, true), forLimit)')
    const run = block("registerCommand('ui.pane.autoReclaim',", '// "Reclaim now" asked by the backend')
    expect(run).toContain("String(a.reason ?? ''))")
  })
})
