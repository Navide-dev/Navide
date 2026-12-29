// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { transformWithEsbuild } from 'vite'
import { KICKOFF_ECHO_WAIT_MS, MAX_KICKOFF_ATTEMPTS, runPipelineKickoff } from '../../lib/cliCoordination'
import { waitUntilTurnEnds } from '../../lib/pipelineDelivery'
import { linearPipelineDag, RUN_SLOT_STUB } from './pipelineDagTestStub'

// A pipeline used to pre-spawn EVERY stage the moment Start was pressed, so an
// N-stage run held N×M CLIs at once and paid the ~190MB-per-claude floor for
// stages nobody had reached. The run now warms one stage ahead: stage 01 at
// start, and stage i+1 only once stage i is running.
//
// App.vue mounts backend/terminal/onboarding lifecycles, so it cannot be
// mounted here (same reasoning as App.pipelineActions.test.ts). "Only stage 01
// spawned" is a claim about what RAN, not about what the source says, so the
// functions are lifted out of App.vue, compiled, and executed against stubs.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(startMarker: string, endMarker: string): string {
  const start = appSource.indexOf(startMarker)
  expect(start, `${startMarker} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf(endMarker, start + startMarker.length)
  expect(end, `${endMarker} should exist after ${startMarker}`).toBeGreaterThan(-1)
  return appSource.slice(start, end)
}

const preSpawnSource = block(
  'async function preSpawnStage(index: number): Promise<void> {',
  '\n/** Build cross-stage context',
)

const startSource = block(
  'async function onPipelineStart(payload: { task: string; workspacePath: string; pipelineId?: string',
  '\n/** Before firing 🎉',
)

const prewarmSource = block(
  'const stagePrewarms = new Map<number, Promise<void>>()',
  '\n/** Spawn all slots for one stage WITHOUT injecting kickoffs.',
)

const activateSource = block(
  'async function activateStage(index: number, opts: { only?: string; note?: string } = {}): Promise<void> {',
  '\nasync function spawnPipelineStage(',
)

interface Slot {
  label: string
  agentKey: string
  roleKey: string
}
interface Stage {
  id: string
  title: string
  slots: Slot[]
  allowQuestions?: boolean
  docQuery?: string
}

/** Three stages of two slots each — the shape the whole point is about: the
 *  old code held 6 CLIs, the new one never holds more than 4. */
function stages(count = 3, slotsPerStage = 2): Stage[] {
  return Array.from({ length: count }, (_, i) => ({
    id: `S${i + 1}`,
    title: `Stage ${i + 1}`,
    slots: Array.from({ length: slotsPerStage }, (_, s) => ({
      label: `slot${s + 1}`,
      agentKey: 'claude',
      roleKey: 'dev',
    })),
  }))
}

type SpawnCall = { stageId: string; slotLabel: string }

// ── Start: stage 01 and nothing else ────────────────────────────────────────

/** onPipelineStart plus the REAL preSpawnStage, with activateStage stubbed out.
 *  Stubbing activation is what isolates the question: everything stage 02 and
 *  later gets is warmed from inside activateStage (covered below), so whatever
 *  spawns here is what Start itself decided to spawn. */
async function loadStart(over: { stageCount?: number } = {}) {
  const { code } = await transformWithEsbuild(
    `${RUN_SLOT_STUB}\n${preSpawnSource}\n${startSource}\nreturn { onPipelineStart, preSpawnStage }`,
    'AppPipelineStart.ts',
    { loader: 'ts' },
  )
  const spawned: SpawnCall[] = []
  const stageList = stages(over.stageCount ?? 3)
  const pipeline = {
    state: 'idle' as string,
    workspacePath: '',
    task: '',
    stageIndex: -1,
    globalManager: null as unknown,
    log: [] as string[],
  }
  const activateStage = vi.fn(async (_index: number) => {})
  const factory = new Function(
    'pipeline',
    'pipelinesApi',
    'runPipelineId',
    'stagesApi',
    'panes',
    'stageCompletions',
    'currentRunGroupId',
    'existingProject',
    'pipelineRunWorkspace',
    'registerStage',
    'releaseStageSlot',
    'pipelineLog',
    'pipelineRunGroupName',
    'createRunGroup',
    'deriveGlobalManager',
    'applyProjectPaths',
    'sendQuiet',
    'spawnPane',
    'activateStage',
    'startGlobalManagerRouter',
    'pipelineDag',
    'runEndingSlots',
    'runPaneSentAt',
    code,
  )
  const api = factory(
    pipeline,
    { activePipelineId: { value: 'pl-1' }, setActivePipeline: vi.fn(), error: { value: '' } },
    { value: '' },
    { isLoaded: { value: true }, stages: { value: stageList }, refresh: vi.fn(), error: { value: '' } },
    { value: [] as unknown[] },
    new Map(),
    { value: 'rg-1' },
    { value: null },
    '',
    vi.fn(),
    vi.fn(),
    (line: string) => pipeline.log.push(line),
    () => 'Pipeline',
    vi.fn(),
    () => null,
    vi.fn(),
    vi.fn(async () => null),
    vi.fn(async (opts: { stageId: string; slotLabel: string }) => {
      spawned.push({ stageId: opts.stageId, slotLabel: opts.slotLabel })
      return `pane-${spawned.length}`
    }),
    activateStage,
    vi.fn(),
    linearPipelineDag().dag,
    new Set<string>(),
    new Map(),
  )
  return { api, spawned, stageList, pipeline, activateStage }
}

describe('pressing Start pre-spawns stage 01 only', () => {
  it('spawns the first stage\'s slots and no later stage\'s', async () => {
    const { api, spawned, activateStage } = await loadStart()
    await api.onPipelineStart({ task: 'ship it', workspacePath: '/tmp/ws' })
    // Two slots, both in stage 01. The old code spawned all six here.
    expect(spawned).toEqual([
      { stageId: 'S1', slotLabel: 'slot1' },
      { stageId: 'S1', slotLabel: 'slot2' },
    ])
    expect(spawned.some((s) => s.stageId === 'S2')).toBe(false)
    expect(spawned.some((s) => s.stageId === 'S3')).toBe(false)
    // …and the run really did start, so the assertion above is not just an
    // early return that spawned nothing.
    expect(activateStage.mock.calls).toEqual([[0]])
  })

  it('still spawns the whole of stage 01, not one slot of it', async () => {
    // The look-ahead is per STAGE. A regression that warmed slot-by-slot would
    // leave stage 01 short a worker and the stage waiting on N/N forever.
    const { api, spawned } = await loadStart({ stageCount: 1 })
    await api.onPipelineStart({ task: 'ship it', workspacePath: '/tmp/ws' })
    expect(spawned).toHaveLength(2)
  })
})

// ── Look-ahead: activateStage warms exactly one stage ahead ─────────────────

/** The prewarm bookkeeping plus the REAL activateStage, with preSpawnStage
 *  stubbed so the pre-warms it triggers can be counted (and deferred). */
async function loadActivate(over: {
  stageCount?: number
  /** Per-pane kickoff injection; default: every kickoff lands. */
  injectPane?: (paneId: string, text: string, tag: string, preserve: boolean, x: unknown, evidence?: { echo?: unknown }) => Promise<boolean>
  heldKickoffCopy?: (paneId: string, text: string) => unknown
  /** Every pane's role status as the pre-spawn left it; default 'sent'. */
  injectionStatus?: string
  /** The role registry's lookup; default: no role found. */
  findRole?: (key: string) => unknown
  /** Whether a pane sits on a CLI prompt; default: none does. */
  paneParkedOnPrompt?: (paneId: string) => boolean
  /** A pane whose folder waits for the user: what they answer, and when. */
  heldStart?: { paneId: string; answered: Promise<'declined' | null> }
  /** Whether a pane is still in a turn; default: none is. */
  paneTurnBusy?: (paneId: string) => boolean
} = {}) {
  const { code } = await transformWithEsbuild(
    `${RUN_SLOT_STUB}\n${prewarmSource}\n${activateSource}\nreturn { activateStage, awaitStagePrewarm, prewarmNextStage }`,
    'AppPipelineActivate.ts',
    { loader: 'ts' },
  )
  const stageList = stages(over.stageCount ?? 3)
  const prewarmed: number[] = []
  let gate: Promise<void> | null = null
  const preSpawnStage = vi.fn(async (index: number) => {
    prewarmed.push(index)
    if (gate) await gate
  })
  const pipeline = { state: 'running' as string, stageIndex: 0, workspacePath: '/tmp/ws', task: 'ship it', log: [] as string[] }
  /** Backend sends, kickoff failures and watcher arms, in the order they happened. */
  const events: string[] = []
  const heldKickoffPanes = new Set<string>()
  const failRunOnKickoff = vi.fn(async (index: number, label: string, reason: string, _held?: boolean, _reported?: boolean, _needsUser?: boolean) => {
    events.push(`fail ${index}/${label}: ${reason}`)
    // What tearDownPipelineOrchestration does first, synchronously.
    pipeline.state = 'aborted'
  })
  const startStageWatcher = vi.fn((index: number, paneId: string) => { events.push(`watch ${index} ${paneId}`) })
  // Every slot already has a live, role-injected pane, which is the state a
  // pre-spawn leaves behind — so activateStage takes its normal path rather
  // than the never-pre-spawned fallback.
  const panes = {
    value: stageList.flatMap((stage) =>
      stage.slots.map((slot, i) => ({
        id: `${stage.id}-${i}`,
        stageId: stage.id,
        slotLabel: slot.label,
        origin: 'pipeline',
        realized: true,
        roleKey: slot.roleKey,
        injectionStatus: over.injectionStatus ?? 'sent',
        kickoffStatus: 'none',
        sessionMarker: 'm',
      })),
    ),
  }
  let heldState: 'waiting' | 'declined' | null = 'waiting'
  const releaseStageSlot = vi.fn()
  const factory = new Function(
    'pipeline',
    'stagesApi',
    'panes',
    'paneRefs',
    'stageCompletions',
    'currentRunGroupId',
    'preSpawnStage',
    'pipelineLog',
    'fetchDocPrefix',
    'stageCommanderSlot',
    'buildStageContext',
    'renderSlotKickoff',
    'sessionMarkerLine',
    'registerStage',
    'releaseStageSlot',
    'persistPaneMuted',
    'onKill',
    'paneAlive',
    'injectPane',
    'syncViews',
    'sendQuiet',
    'applyProjectPaths',
    'startStageWatcher',
    'startRouterPoll',
    'ensureStageRouter',
    'armRouterCursors',
    'rolesApi',
    'sleep',
    'waitForActivityThenSettle',
    'agentSpecs',
    'roleLabel',
    'ROLE_STANDBY_SUFFIX',
    'runPipelineKickoff',
    'MAX_KICKOFF_ATTEMPTS',
    'pipelineDag',
    'failRunOnKickoff',
    'heldKickoffCopy',
    'kickoffCopyInBox',
    'heldKickoffPanes',
    'paneParkedOnPrompt',
    'PARKED_ON_PROMPT_REASON',
    'paneTurnBusy',
    'waitUntilTurnEnds',
    'runEnding',
    'markRunEnding',
    'TURN_END_WAIT_MS',
    'turnStillOpen',
    'turnEndUnconfirmed',
    'logInjectEvidence',
    'awaitRoleTurn',
    'watchKickoffAfterFailure',
    'runPaneSentAt',
    'kickoffPacing',
    'KICKOFF_ECHO_WAIT_MS',
    'heldStarts',
    code,
  )
  const api = factory(
    pipeline,
    { stages: { value: stageList } },
    panes,
    {},
    new Map(),
    { value: 'rg-1' },
    preSpawnStage,
    (line: string) => pipeline.log.push(line),
    async () => '',
    // No commander, so the Manager router wiring stays out of the way.
    () => null,
    () => '',
    () => 'kickoff',
    () => '',
    vi.fn(),
    releaseStageSlot,
    vi.fn(),
    vi.fn(),
    () => true,
    vi.fn(over.injectPane ?? (async () => true)),
    vi.fn(),
    vi.fn(async (type: string, payload: Record<string, unknown>) => {
      events.push(`send ${type}${type === 'pipeline.stage_spawn' ? ` ${payload.stage_index} ${payload.pane_id}` : ''}`)
      return null
    }),
    vi.fn(),
    startStageWatcher,
    vi.fn(),
    vi.fn(),
    vi.fn(),
    { find: over.findRole ?? (() => null) },
    vi.fn(async () => {}),
    vi.fn(async () => 'settled'),
    [],
    () => '',
    '',
    runPipelineKickoff,
    MAX_KICKOFF_ATTEMPTS,
    linearPipelineDag().dag,
    failRunOnKickoff,
    vi.fn(over.heldKickoffCopy ?? (() => undefined)),
    () => ({ holds: () => false, submit: async () => false }),
    heldKickoffPanes,
    over.paneParkedOnPrompt ?? (() => false),
    'the pane is waiting on a CLI prompt',
    over.paneTurnBusy ?? (() => false),
    waitUntilTurnEnds,
    // No slot here fails the run before failRunOnKickoff does.
    () => false,
    vi.fn(),
    // The turn checks read the test's own turn-busy stub; no role turn is waited on.
    90_000,
    (paneId: string) => (over.paneTurnBusy ?? (() => false))(paneId),
    () => false,
    vi.fn(),
    async () => 'ended',
    vi.fn(),
    new Map(),
    () => ({}),
    KICKOFF_ECHO_WAIT_MS,
    {
      settled: async (id: string) => { if (id === over.heldStart?.paneId) heldState = await over.heldStart.answered },
      state: (id: string) => (id === over.heldStart?.paneId ? heldState : null),
    },
  )
  return {
    api,
    prewarmed,
    events,
    failRunOnKickoff,
    startStageWatcher,
    releaseStageSlot,
    heldKickoffPanes,
    pipeline,
    preSpawnStage,
    /** Make every pre-spawn from here on hang until the returned resolver runs. */
    deferPreSpawn: () => {
      let resolve = (): void => {}
      gate = new Promise<void>((r) => { resolve = r })
      return () => { gate = null; resolve() }
    },
  }
}

describe('activating a stage warms the next one', () => {
  beforeEach(() => { vi.clearAllMocks() })

  it('pre-warms stage 02 once stage 01 is running', async () => {
    const { api, prewarmed } = await loadActivate()
    await api.activateStage(0)
    // Exactly one stage ahead: warming two would put the peak back up.
    expect(prewarmed).toEqual([1])
  })

  it('warms the stage after this one, not the same one again', async () => {
    const { api, prewarmed, pipeline } = await loadActivate()
    // Every caller points the run at the stage before activating it.
    pipeline.stageIndex = 1
    await api.activateStage(1)
    expect(prewarmed).toEqual([2])
  })

  it('does not warm past the end of the pipeline on the final stage', async () => {
    // index + 1 === stages.length. A missing bounds check here either throws
    // out of the fire-and-forget promise (an unhandled rejection with no caller)
    // or registers a pre-warm for a stage that does not exist.
    const { api, prewarmed, pipeline } = await loadActivate()
    pipeline.stageIndex = 2
    await expect(api.activateStage(2)).resolves.toBeUndefined()
    expect(prewarmed).toEqual([])
  })

  it('does not start a second pre-warm for a stage already warming', async () => {
    // activateStage can be reached twice for the same index (a stage whose
    // slots release and re-register), and the second call must join the
    // in-flight warm rather than spawn its CLIs again.
    const { api, prewarmed } = await loadActivate()
    api.prewarmNextStage(0)
    api.prewarmNextStage(0)
    expect(prewarmed).toEqual([1])
  })

  it('waits for an in-flight pre-warm before reading the stage\'s panes', async () => {
    // The hand-off can beat the pre-warm: a fast stage reaches activateStage(i)
    // while stage i is still booting. Without the await, every slot reads as
    // never-pre-spawned and the stage is spawned a second time.
    const { api, deferPreSpawn } = await loadActivate()
    const release = deferPreSpawn()
    await api.activateStage(0)
    let settled = false
    const pending = api.activateStage(1).then(() => { settled = true })
    // Drains every microtask, so an activateStage that did NOT wait would have
    // run to completion by here.
    await new Promise((r) => setTimeout(r, 0))
    expect(settled).toBe(false)
    release()
    await pending
    expect(settled).toBe(true)
  })
})

// ── #448 (review of #453): a kickoff that failed ends the run safely ─────────

describe('a stage whose kickoff fails', () => {
  beforeEach(() => { vi.clearAllMocks() })

  it('records the stage as spawned before failing the run, so a resume continues at this stage', async () => {
    // pipeline.stage_spawn is the only thing that marks the previous stage
    // completed and this one running. Aborting first left the previous stage
    // `running`, the abort marked it `aborted`, and resume re-ran it.
    const { api, pipeline, events } = await loadActivate({ injectPane: async () => false })
    pipeline.stageIndex = 1
    await api.activateStage(1)
    const spawn = events.findIndex((e) => e.startsWith('send pipeline.stage_spawn 1'))
    const fail = events.findIndex((e) => e.startsWith('fail 1/'))
    expect(spawn, 'stage_spawn for the failed stage').toBeGreaterThan(-1)
    expect(fail, 'the run fails').toBeGreaterThan(spawn)
  })

  it('does not warm the next stage of a run that failed', async () => {
    const { api, pipeline, prewarmed } = await loadActivate({ injectPane: async () => false })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect(pipeline.state).toBe('aborted')
    expect(prewarmed).toEqual([])
  })

  it('a sibling whose kickoff lands after the run failed records and arms nothing', async () => {
    let releaseSibling = (): void => {}
    const siblingMayLand = new Promise<void>((r) => { releaseSibling = r })
    const { api, pipeline, events, startStageWatcher, failRunOnKickoff } = await loadActivate({
      injectPane: async (paneId, _text, _tag, _p, _x, evidence) => {
        if (paneId === 'S1-0') {
          // Held: reached the input box, never submitted. Stops after one attempt.
          if (evidence) evidence.echo = 'tail'
          return false
        }
        await siblingMayLand
        return true
      },
    })
    failRunOnKickoff.mockImplementation(async (index: number, label: string, reason: string) => {
      events.push(`fail ${index}/${label}: ${reason}`)
      pipeline.state = 'aborted'
      releaseSibling()
    })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect(events.filter((e) => e.startsWith('send pipeline.stage_spawn'))).toEqual(['send pipeline.stage_spawn 0 S1-0'])
    expect(startStageWatcher).not.toHaveBeenCalled()
  })

  it('a resumed slot parked on a permission box gets nothing typed into it, and the run stops there', async () => {
    // 0.2.37 VM round: the kickoff's Enter answered "Yes" on the box, and the
    // old turn's end then completed the stage. Nothing reaches the parked
    // pane — not the kickoff, not a held copy's Enter — and no watcher arms.
    const inject = vi.fn(async (_paneId: string, ..._rest: unknown[]) => true)
    const submit = vi.fn(async () => true)
    const { api, pipeline, events, failRunOnKickoff, startStageWatcher } = await loadActivate({
      injectPane: inject,
      heldKickoffCopy: (paneId) => (paneId === 'S1-0' ? { holds: () => true, submit } : undefined),
      paneParkedOnPrompt: (paneId) => paneId === 'S1-0',
    })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect(inject.mock.calls.map((c) => c[0])).not.toContain('S1-0')
    expect(submit).not.toHaveBeenCalled()
    expect(failRunOnKickoff).toHaveBeenCalledWith(0, 'slot1', 'the pane is waiting on a CLI prompt', false, false, true)
    expect(events).toContain('send pipeline.stage_spawn 0 S1-0')
    expect(startStageWatcher.mock.calls.map((c) => c[1])).not.toContain('S1-0')
  })

  it('a slot whose folder waits for the user gets its kickoff once they allow it, however long that takes', async () => {
    let answer = (_: 'declined' | null): void => {}
    const answered = new Promise<'declined' | null>((r) => { answer = r })
    const inject = vi.fn(async (_paneId: string, ..._rest: unknown[]) => true)
    const { api, failRunOnKickoff } = await loadActivate({ injectPane: inject, heldStart: { paneId: 'S1-0', answered } })
    const run = api.activateStage(0)
    await new Promise((r) => setTimeout(r, 0))
    expect(inject.mock.calls.map((c) => c[0])).not.toContain('S1-0')
    answer(null)
    await run
    expect(inject.mock.calls.filter((c) => c[0] === 'S1-0')).toHaveLength(1)
    expect(failRunOnKickoff).not.toHaveBeenCalled()
  })

  it('a slot whose folder they refused is released, with nothing typed', async () => {
    const inject = vi.fn(async (_paneId: string, ..._rest: unknown[]) => true)
    const { api, releaseStageSlot } = await loadActivate({
      injectPane: inject, heldStart: { paneId: 'S1-0', answered: Promise.resolve('declined') },
    })
    await api.activateStage(0)
    expect(inject.mock.calls.map((c) => c[0])).not.toContain('S1-0')
    expect(releaseStageSlot).toHaveBeenCalledExactlyOnceWith(0, 'S1-0', expect.stringContaining('not allowed to start'))
  })

  it('a slot whose pane comes up on a prompt between attempts stops without typing again', async () => {
    let parked = false
    const inject = vi.fn(async (_paneId: string, _t: string, _g: string, _p: boolean, _x: unknown, evidence?: { echo?: unknown }) => {
      parked = true
      if (evidence) evidence.echo = null
      return false
    })
    const { api, pipeline, failRunOnKickoff, startStageWatcher } = await loadActivate({
      injectPane: inject,
      paneParkedOnPrompt: () => parked,
    })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect(failRunOnKickoff.mock.calls[0][2]).toBe('the pane is waiting on a CLI prompt')
    expect(failRunOnKickoff.mock.calls[0][5]).toBe(true)
    expect(startStageWatcher).not.toHaveBeenCalled()
  })

  it('a resumed slot still in its previous turn gets its kickoff only after that turn ends, and arms from then', async () => {
    // Point 4 of the same VM round: the old turn's turn_complete must not read
    // as the kickoff's. Nothing is typed while the turn runs, and the watcher's
    // arm time is taken at the injection, after the turn ended.
    const order: string[] = []
    let polls = 0
    let turnEndedAt = 0
    const inject = vi.fn(async (paneId: string, _t: string, tag: string) => {
      if (paneId === 'S1-0') order.push(`inject ${tag}`)
      return true
    })
    const { api, pipeline, startStageWatcher } = await loadActivate({
      injectPane: inject,
      paneTurnBusy: (paneId) => {
        if (paneId !== 'S1-0') return false
        polls++
        if (polls <= 3) return true
        if (!turnEndedAt) {
          turnEndedAt = Date.now()
          order.push('turn ended')
        }
        return false
      },
    })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect(order[0]).toBe('turn ended')
    expect(order.filter((e) => e.startsWith('inject kickoff'))).toHaveLength(1)
    const armed = startStageWatcher.mock.calls.find((c) => c[1] === 'S1-0') as unknown[] | undefined
    expect(armed).toBeDefined()
    expect(armed![3] as number).toBeGreaterThanOrEqual(turnEndedAt)
  })

  it('a slot whose previous turn stops on a prompt is not typed into either', async () => {
    let parked = false
    let polls = 0
    const inject = vi.fn(async (_paneId: string, ..._rest: unknown[]) => true)
    const { api, pipeline, failRunOnKickoff } = await loadActivate({
      injectPane: inject,
      paneTurnBusy: (paneId) => paneId === 'S1-0' && !parked,
      paneParkedOnPrompt: (paneId) => {
        if (paneId !== 'S1-0') return false
        polls++
        if (polls > 2) parked = true
        return parked
      },
    })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect(inject.mock.calls.map((c) => c[0])).not.toContain('S1-0')
    expect(failRunOnKickoff.mock.calls[0][5]).toBe(true)
  })

  it('remembers a held kickoff, so a resume does not paste it again', async () => {
    const { api, pipeline, heldKickoffPanes, failRunOnKickoff } = await loadActivate({
      injectPane: async (_paneId, _text, _tag, _p, _x, evidence) => {
        if (evidence) evidence.echo = 'tail'
        return false
      },
    })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect([...heldKickoffPanes].sort()).toEqual(['S1-0', 'S1-1'])
    expect(failRunOnKickoff.mock.calls[0][2]).toContain('input box')
    expect(failRunOnKickoff.mock.calls[0][2]).toContain('resume submits it')
    expect(failRunOnKickoff.mock.calls[0][3]).toBe(true)
  })

  it('a resumed slot whose kickoff was held submits the copy in its input box instead of pasting another', async () => {
    const inject = vi.fn(async (_paneId: string, ..._rest: unknown[]) => true)
    const submit = vi.fn(async () => true)
    const { api, pipeline, events } = await loadActivate({
      injectPane: inject,
      heldKickoffCopy: (paneId) => (paneId === 'S1-0' ? { holds: () => true, submit } : undefined),
    })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect(submit).toHaveBeenCalledTimes(1)
    expect(inject.mock.calls.map((c) => c[0])).toEqual(['S1-1'])
    expect(events).toContain('watch 0 S1-0')
  })
})

describe('a slot whose role prompt never reached its agent (#448)', () => {
  beforeEach(() => { vi.clearAllMocks() })
  const findRole = () => ({ label: 'team', system_prompt: 'you are on the team' })
  const isRole = (tag: string) => tag.startsWith('role:')

  it('retries a role that failed at pre-spawn before sending the kickoff', async () => {
    const tags: Array<[string, string]> = []
    const { api, pipeline, events } = await loadActivate({
      injectionStatus: 'failed',
      findRole,
      injectPane: async (paneId, _text, tag) => { tags.push([paneId, tag]); return true },
    })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect(tags.filter(([pane]) => pane === 'S1-0').map(([, tag]) => tag)).toEqual(['role:team', 'kickoff:stage-S1'])
    expect(events).toContain('watch 0 S1-0')
    expect(pipeline.log.some((l) => l.includes('role') && l.includes('retry'))).toBe(true)
  })

  it('fails the run with the reason, and sends no kickoff, when the retried role fails too', async () => {
    const tags: string[] = []
    const { api, pipeline, events, failRunOnKickoff, startStageWatcher } = await loadActivate({
      injectionStatus: 'failed',
      findRole,
      injectPane: async (_paneId, _text, tag) => { tags.push(tag); return !isRole(tag) },
    })
    pipeline.stageIndex = 1
    await api.activateStage(1)
    expect(tags.some((t) => t.startsWith('kickoff:'))).toBe(false)
    expect(failRunOnKickoff).toHaveBeenCalled()
    expect(failRunOnKickoff.mock.calls[0][2]).toContain('role prompt never reached the agent')
    expect(startStageWatcher).not.toHaveBeenCalled()
    const spawn = events.findIndex((e) => e.startsWith('send pipeline.stage_spawn 1'))
    const fail = events.findIndex((e) => e.startsWith('fail 1/'))
    expect(spawn, 'stage_spawn for the failed stage').toBeGreaterThan(-1)
    expect(fail).toBeGreaterThan(spawn)
  })

  it('fails the run when a deferred role does not land, instead of sending the kickoff anyway', async () => {
    const tags: string[] = []
    const { api, pipeline, failRunOnKickoff } = await loadActivate({
      injectionStatus: 'skipped',
      findRole,
      injectPane: async (_paneId, _text, tag) => { tags.push(tag); return !isRole(tag) },
    })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect(tags.some((t) => t.startsWith('kickoff:'))).toBe(false)
    expect(failRunOnKickoff.mock.calls[0][2]).toContain('role prompt never reached the agent')
  })

  it('a role that landed at pre-spawn is not injected again', async () => {
    const tags: string[] = []
    const { api, pipeline } = await loadActivate({
      findRole,
      injectPane: async (_paneId, _text, tag) => { tags.push(tag); return true },
    })
    pipeline.stageIndex = 0
    await api.activateStage(0)
    expect(tags.some(isRole)).toBe(false)
  })

  it('the spawn-time path fails the run instead of sending the kickoff after a failed role', () => {
    const schedule = block('function scheduleInjection(pane: ActivePane): void {', '\ninterface SpawnInternal')
    const roleFail = schedule.slice(schedule.indexOf('role injection failed'))
    expect(roleFail.slice(0, 400)).toContain('not sending the kickoff')
    expect(roleFail.slice(0, 400)).toContain("await failRunOnKickoff(roleStageIndex, pane.slotLabel ?? '', 'role prompt never reached the agent')")
  })
})
