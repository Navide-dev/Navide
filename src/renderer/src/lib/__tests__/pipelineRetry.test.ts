import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { usePipelineDag } from '../../composables/usePipelineDag'
import { applyGraphOps, applyPipelineLimits, DEFAULT_LIMITS, deriveGraphFromStages, deriveStagesFromGraph, validateGraph, type PipelineGraph } from '../pipelineGraph'
import { buildDagPlan, createRunState, kickoffHints, rejectGate, rejectStalls, STALL_REPEATS, takeRetry } from '../pipelineDagRun'
import type { Stage } from '../../data/stages'

function stage(id: string, labels: string[]): Stage {
  return {
    id, title: id, shortTitle: id, question: '', description: '', recommendedRoles: [], sentinel: '', allowQuestions: false, docQuery: '',
    slots: labels.map((label) => ({ agentKey: 'claude', roleKey: '', label, kickoffBody: `do ${label}` })),
  } as Stage
}
const STAGES = [stage('01', ['a']), stage('02', ['b'])]

/** The policy written onto the node as stored, unchecked (validateGraph's input). */
function withRetry(retry: unknown): PipelineGraph {
  const g = deriveGraphFromStages(STAGES)
  g.nodes.find((n) => n.id === 'n-01-0')!.retry = retry as never
  return g
}

describe('retry policy: validation (mirrors the backend)', () => {
  it('accepts maxTries 1..20 and waitMs 0..1800000 on a slot by default', () => {
    expect(validateGraph(withRetry({ maxTries: 20, waitMs: 1_800_000 }))).toEqual([])
    expect(validateGraph(withRetry({ maxTries: 1 }))).toEqual([])
  })

  it.each([
    [{ maxTries: 0 }, 'node n-01-0: retry.maxTries must be an integer 1..20'],
    [{ maxTries: 21 }, 'node n-01-0: retry.maxTries must be an integer 1..20'],
    [{ maxTries: 2.5 }, 'node n-01-0: retry.maxTries must be an integer 1..20'],
    [{ maxTries: 2, waitMs: -1 }, 'node n-01-0: retry.waitMs must be an integer 0..1800000'],
    [{ maxTries: 2, waitMs: 1_800_001 }, 'node n-01-0: retry.waitMs must be an integer 0..1800000'],
    [{ maxTries: 2, backoff: 2 }, 'node n-01-0: retry takes only maxTries and waitMs'],
    [[2], 'node n-01-0: retry must be {maxTries, waitMs?}'],
  ])('refuses %j', (retry, msg) => {
    expect(validateGraph(withRetry(retry))).toContain(msg)
  })

  it('only slot nodes carry retry, and set_retry with null removes it', () => {
    const g = withRetry({ maxTries: 3 })
    g.nodes[0].retry = { maxTries: 2 }
    expect(validateGraph(g)).toContain('node trigger: only slot and subpipeline nodes carry retry')
    const set = applyGraphOps(deriveGraphFromStages(STAGES), [{ op: 'set_retry', id: 'n-01-0', retry: { maxTries: 3, waitMs: 10 } }])
    expect(set.nodes.find((n) => n.id === 'n-01-0')!.retry).toEqual({ maxTries: 3, waitMs: 10 })
    const cleared = applyGraphOps(set, [{ op: 'set_retry', id: 'n-01-0', retry: null }])
    expect(cleared.nodes.find((n) => n.id === 'n-01-0')!.retry).toBeUndefined()
    expect(() => applyGraphOps(cleared, [{ op: 'set_retry', id: 'trigger', retry: { maxTries: 2 } }])).toThrow('only slot and subpipeline nodes can retry')
  })
})

describe('retry turns', () => {
  it('takes maxTries - 1 retries, then answers null', () => {
    const g = withRetry({ maxTries: 3, waitMs: 1500 })
    const plan = buildDagPlan(g, deriveStagesFromGraph(g, STAGES))
    const state = createRunState(plan)
    expect(takeRetry(plan, state, 'n-01-0', 'boom')).toMatchObject({ attempt: 2, maxTries: 3, waitMs: 1500 })
    expect(state.nodes['n-01-0']).toMatchObject({ status: 'pending', error: 'boom' })
    expect(takeRetry(plan, state, 'n-01-0', 'boom again')?.note).toBe('[重試 第 3/3 次 — 上次失敗：boom again]')
    expect(takeRetry(plan, state, 'n-01-0', 'third')).toBeNull()
    expect(takeRetry(plan, state, 'n-02-0', 'no policy')).toBeNull()
  })

  it('maxTries 1 means no retry', () => {
    const g = withRetry({ maxTries: 1 })
    const plan = buildDagPlan(g, deriveStagesFromGraph(g, STAGES))
    expect(takeRetry(plan, createRunState(plan), 'n-01-0', 'x')).toBeNull()
  })

  it('a reject loop gives the nodes it re-runs their tries back', () => {
    const g = applyGraphOps(withRetry({ maxTries: 2 }), [
      { op: 'add_node', node: { id: 'gate', kind: 'gate', position: { x: 0, y: 0 } }, after: ['n-02-0'] },
      { op: 'add_edge', edge: { id: 'rej', from: 'gate', to: 'n-01-0', kind: 'reject', maxLoops: 2 } },
    ])
    const plan = buildDagPlan(g, deriveStagesFromGraph(g, STAGES))
    const state = createRunState(plan)
    expect(takeRetry(plan, state, 'n-01-0', 'x')).not.toBeNull()
    expect(takeRetry(plan, state, 'n-01-0', 'x')).toBeNull()
    expect(rejectGate(plan, state, 'gate').kind).toBe('loop')
    expect(takeRetry(plan, state, 'n-01-0', 'x')).not.toBeNull()
  })

  it('a retrying node is told how to report a failure; a legacy node is not', () => {
    const g = withRetry({ maxTries: 2 })
    const plan = buildDagPlan(g, deriveStagesFromGraph(g, STAGES))
    expect(kickoffHints(plan, 'n-01-0', '0123456789abcdef')).toContain('這一步會重試')
    expect(kickoffHints(plan, 'n-02-0', '0123456789abcdef')).toBe('')
  })
})

describe('usePipelineDag reads ---NODE-FAILED--- only where it is asked for', () => {
  async function dagFor(graph: PipelineGraph | null) {
    const dag = usePipelineDag({
      send: async (type) => (type === 'pipelines.graph.get' ? (graph ? { derived: false, graph } : { derived: true }) : {}),
      log: () => {},
      workspacePath: () => '/ws',
    })
    await dag.begin('p', graph ? deriveStagesFromGraph(graph, STAGES) : STAGES)
    return dag
  }

  it('a legacy node never reports a failure or retries (R8)', async () => {
    const dag = await dagFor(null)
    dag.expandKickoff('a', 0, 'a')
    expect(dag.signalNonce(0, 'a')).toBe('')
    dag.slotStarted(0, 'a', 'pane-a')
    expect(dag.reportedFailure(0, 'a', 'x\n---NODE-FAILED: broke---')).toBe('')
    expect(dag.retryAfterFailure(0, 'a', 'broke')).toBeNull()
    expect(dag.routesFailure(0, 'a')).toBe(false)
  })

  it('a retrying node reports while running, retries, and is quiet while it waits', async () => {
    const dag = await dagFor(withRetry({ maxTries: 2 }))
    dag.expandKickoff('a', 0, 'a')
    const first = dag.signalNonce(0, 'a')
    const failed = `x\n---NODE-FAILED:${first}: broke---`
    expect(dag.reportedFailure(0, 'a', failed)).toBe('')
    dag.slotStarted(0, 'a', 'pane-a')
    // Only with the kickoff's code: none, or a code-shaped wrong one, is ignored.
    expect(dag.reportedFailure(0, 'a', 'x\n---NODE-FAILED: broke---')).toBe('')
    expect(dag.reportedFailure(0, 'a', 'x\n---NODE-FAILED:ffffffffffffffff: broke---')).toBe('')
    expect(dag.reportedFailure(0, 'a', failed)).toBe('broke')
    expect(dag.retryAfterFailure(0, 'a', 'broke')).toMatchObject({ attempt: 2 })
    // Pending until the retry's kickoff: a late signal from the failed try is ignored.
    expect(dag.reportedFailure(0, 'a', failed)).toBe('')
    // The retry's kickoff names a new code: the failed try's signal, still on
    // screen, cannot fail the new try.
    dag.expandKickoff('a', 0, 'a')
    expect(dag.signalNonce(0, 'a')).not.toBe(first)
    dag.slotStarted(0, 'a', 'pane-a')
    expect(dag.reportedFailure(0, 'a', failed)).toBe('')
    expect(dag.nodeStates.value['n-01-0']).toMatchObject({ status: 'running', attempts: 2 })
    expect(dag.retryAfterFailure(0, 'a', 'broke twice')).toBeNull()
  })
})

describe('retry and loop ceilings set to no limit', () => {
  beforeEach(() => applyPipelineLimits({ max_tries: null, max_retry_wait_ms: null, max_loops: null }))
  afterEach(() => applyPipelineLimits(DEFAULT_LIMITS))

  it('take values past the old ceilings, and still refuse less than one', () => {
    expect(validateGraph(withRetry({ maxTries: 500, waitMs: 86_400_000 }))).toEqual([])
    expect(validateGraph(withRetry({ maxTries: 0 }))).toContain('node n-01-0: retry.maxTries must be an integer 1 or more')
  })
})

describe('no-progress check', () => {
  it('flags the third identical failure in a row, and a different one starts over', () => {
    const g = withRetry({ maxTries: 20 })
    const plan = buildDagPlan(g, deriveStagesFromGraph(g, STAGES))
    const state = createRunState(plan)
    expect(STALL_REPEATS).toBe(3)
    expect(takeRetry(plan, state, 'n-01-0', 'boom')?.stalled).toBe(false)
    expect(takeRetry(plan, state, 'n-01-0', 'boom')?.stalled).toBe(false)
    expect(takeRetry(plan, state, 'n-01-0', 'other')?.stalled).toBe(false)
    expect(takeRetry(plan, state, 'n-01-0', 'other')?.stalled).toBe(false)
    expect(takeRetry(plan, state, 'n-01-0', 'other')?.stalled).toBe(true)
  })

  it('a gate sent back with the same comment a third time would stall; an empty comment never does', () => {
    const g = deriveGraphFromStages(STAGES)
    const plan = buildDagPlan(g, deriveStagesFromGraph(g, STAGES))
    const state = createRunState(plan)
    expect(rejectStalls(state, 'gate', 'fix the tests')).toBe(false)
    state.repeats = { gate: { reason: 'fix the tests', count: 2 } }
    expect(rejectStalls(state, 'gate', 'fix the tests')).toBe(true)
    expect(rejectStalls(state, 'gate', 'fix the lint')).toBe(false)
    state.repeats = { gate: { reason: '', count: 9 } }
    expect(rejectStalls(state, 'gate', '')).toBe(false)
  })
})
