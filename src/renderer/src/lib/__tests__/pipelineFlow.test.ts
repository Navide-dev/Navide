import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import type { GraphNode, NodeRunState, PipelineGraph } from '../pipelineGraph'
import { axisMinutes, countSteps, CUT_SHORT, currentRow, flowRows, toneOf } from '../pipelineFlow'

const slot = (id: string): GraphNode => ({
  id, kind: 'slot', label: id, position: { x: 0, y: 0 },
  slot: { agentKey: 'codex', roleKey: 'dev', label: id, kickoffBody: '', isCommander: false },
})
const graphOf = (ids: string[], links: [string, string][]): PipelineGraph => ({
  nodes: ids.map(slot),
  edges: links.map(([from, to]) => ({ id: `${from}-${to}`, from, to, kind: 'main' })),
} as PipelineGraph)
const done = (from: string, to: string): NodeRunState => ({ status: 'done', startedAt: `2026-01-01T00:${from}:00Z`, endedAt: `2026-01-01T00:${to}:00Z` })

describe('flowRows', () => {
  it('splits a small layer into lanes and joins them again', () => {
    const g = graphOf(['a', 'b', 'c', 'd'], [['a', 'b'], ['a', 'c'], ['b', 'd'], ['c', 'd']])
    const rows = flowRows(g, { a: done('00', '01'), b: done('01', '02'), c: { status: 'running', startedAt: '2026-01-01T00:01:00Z' } })
    expect(rows.map((r) => [r.key, r.step, r.lane])).toEqual([['a', 1, 0], ['b', 2, 0], ['c', 2, 1], ['d', 3, 0]])
    expect(rows[0].bottom).toEqual([{ from: 0, to: 0, on: true }, { from: 0, to: 1, on: true }])
    // a → c passes b in the outer lane; b → d passes c in the main one.
    expect(rows[1].top).toContainEqual({ from: 1, to: 1, on: true })
    expect(rows[2].top).toContainEqual({ from: 0, to: 0, on: false })
    expect(rows[3].top).toEqual([{ from: 0, to: 0, on: false }, { from: 1, to: 0, on: false }])
    expect(currentRow(rows)).toBe(2)
  })

  it('folds a wide layer into one row whose counts add up', () => {
    const ids = Array.from({ length: 30 }, (_, i) => `q${i}`)
    const g = graphOf(['a', ...ids, 'z'], ids.flatMap((id): [string, string][] => [['a', id], [id, 'z']]))
    const nodes: Record<string, NodeRunState> = { a: done('00', '01') }
    ids.forEach((id, i) => { nodes[id] = i < 2 ? { status: 'failed' } : i < 16 ? done('01', '03') : { status: i < 20 ? 'running' : 'pending' } })
    const rows = flowRows(g, nodes)
    expect(rows).toHaveLength(3)
    expect(rows[1].tone).toBe('bad')
    expect(rows[1].steps.map((s) => s.id)).toEqual(ids)
    expect(countSteps(rows[1].steps)).toEqual({ bad: 2, await: 0, live: 4, todo: 10, ok: 14, off: 0 })
    expect(rows[1].bottom).toEqual([{ from: 0, to: 0, on: false }])
  })

  it('takes a link round a step it does not touch', () => {
    const two = flowRows(graphOf(['a', 'b', 'c', 'd', 'e'], [['a', 'b'], ['a', 'c'], ['b', 'e'], ['c', 'd']]), {})
    const c = two.findIndex((r) => r.key === 'c')
    expect(two[c].lane).toBe(1)
    expect(two[c].top).toContainEqual({ from: 2, to: 2, on: false, round: true })
    const skip = flowRows(graphOf(['a', 'b', 'c'], [['a', 'b'], ['b', 'c'], ['a', 'c']]), {})
    expect(skip[1].top).toContainEqual({ from: 1, to: 1, on: false, round: true })
    expect(skip[2].top).toContainEqual({ from: 1, to: 0, on: false, round: true })
  })

  it('blames only the step that failed, not the ones it cut short', () => {
    const cut: NodeRunState = { ...done('01', '02'), status: 'failed', error: 'run stopped: slot "a" failed (no CLI)' }
    const rows = flowRows(graphOf(['a', 'b'], []), { a: { ...done('01', '02'), status: 'failed', error: 'no CLI' }, b: cut })
    expect(rows.map((r) => r.tone)).toEqual(['bad', 'todo'])
    // The engine's wording, which this reads.
    const app = readFileSync(join(__dirname, '../../App.vue'), 'utf8')
    const reasons = [...app.matchAll(/pipelineDag\.end\('failed', `([^`]*)/g)].map((m) => m[1])
    expect(reasons.length).toBeGreaterThan(0)
    expect(reasons.filter((r) => !r.startsWith(CUT_SHORT))).toEqual([])
  })

  it('is at the step being redone after a gate sent the work back', () => {
    const g = graphOf(['write', 'gate'], [['write', 'gate']])
    const nodes: Record<string, NodeRunState> = { write: { status: 'running' }, gate: { ...done('01', '02'), status: 'rejected' } }
    expect(currentRow(flowRows(g, nodes))).toBe(0)
    expect(flowRows(g, nodes, [], false)[1].tone).toBe('bad')
  })

  it('leaves a row open while one of its steps still runs', () => {
    const ids = ['a', 'b', 'c', 'd', 'e', 'f']
    const rows = flowRows(graphOf(ids, []), { a: done('00', '05'), b: { status: 'running', startedAt: '2026-01-01T00:02:00Z' } })
    expect(rows[0].start).toBe(Date.parse('2026-01-01T00:00:00Z'))
    expect(rows[0].end).toBeNull()
  })

  it('does not draw a link into a step the run skipped as travelled', () => {
    const rows = flowRows(graphOf(['a', 'b'], [['a', 'b']]), { a: done('00', '01'), b: { status: 'skipped', skipReason: 'untaken' } })
    expect(rows[1].tone).toBe('off')
    expect(rows[1].top[0].on).toBe(false)
    expect(currentRow(rows)).toBeNull()
  })

  it('is at the furthest step when a stage was moved on by hand', () => {
    const rows = flowRows(graphOf(['a', 'b', 'c'], [['a', 'b'], ['b', 'c']]), { a: { status: 'running' }, b: { status: 'running' } })
    expect(currentRow(rows)).toBe(1)
  })

  it('never takes a run that was aborted for a finished one', () => {
    const cut: NodeRunState = { ...done('01', '02'), status: 'aborted' }
    const rows = flowRows(graphOf(['a', 'b'], [['a', 'b']]), { a: done('00', '01'), b: cut })
    expect(rows.map((r) => r.tone)).toEqual(['ok', 'todo'])
    expect(currentRow(rows)).toBe(1)
  })

  it('is still at the step that failed, not the one after it', () => {
    expect(currentRow(flowRows(graphOf(['a', 'b'], [['a', 'b']]), { a: { status: 'failed' } }))).toBe(0)
  })
})

describe('toneOf', () => {
  it('does not call a failure that took its error link a failure of the run', () => {
    expect(toneOf({ status: 'failed' })).toBe('bad')
    expect(toneOf({ status: 'failed', errorRouted: true })).toBe('off')
  })
})

describe('axisMinutes', () => {
  it('marks whole minutes, never more than five, and none for a short run', () => {
    expect(axisMinutes(40_000)).toEqual([])
    expect(axisMinutes(4 * 60_000)).toEqual([0, 1, 2, 3, 4])
    for (const m of [1, 7, 19, 61, 500, 5000, 90_000]) expect(axisMinutes(m * 60_000).length).toBeLessThanOrEqual(5)
  })
})
