// View model of the right panel's Flow tab: a pipeline graph plus the run's
// node states, laid out as one narrow column. Each row is a step, or a whole
// layer when so many steps run side by side that one line each would bury the
// rest of the pipeline. Pure; the panel only draws what comes out of here.
import { nodeTitle, stagesByLayer } from '../components/pipeline/pipelineEditorModel'
import { isForwardEdge, layerGraph, type NodeRunState, type PipelineGraph } from './pipelineGraph'
import { builtinTextForUi } from './builtinPipelineText'
import type { Stage } from '../data/stages'

/** A layer wider than this is drawn as one row of cells. */
export const MAX_LANES = 5

export type FlowTone = 'todo' | 'live' | 'await' | 'ok' | 'bad' | 'off'

export interface FlowStep {
  id: string
  title: string
  tone: FlowTone
  run?: NodeRunState
}

/** Half a row of connector: from one lane to another, `on` once travelled. */
export interface FlowSegment {
  from: number
  to: number
  on: boolean
  /** Part of a link that goes round steps it does not touch. */
  round?: boolean
}

export interface FlowRow {
  key: string
  /** Empty when a collapsed layer has no name of its own. */
  title: string
  tone: FlowTone
  /** 1-based layer in the pipeline; side-by-side rows share one. */
  step: number
  lane: number
  steps: FlowStep[]
  top: FlowSegment[]
  bottom: FlowSegment[]
  /** Epoch ms of the first start and the last end; end is null while open. */
  start: number | null
  end: number | null
}

export type FlowCounts = Record<FlowTone, number>

/** How the engine's `end('failed', reason)` marks the steps it cut short
 *  because another one failed. */
export const CUT_SHORT = 'run stopped: '

export function toneOf(run: NodeRunState | undefined, running = true): FlowTone {
  switch (run?.status) {
    // Still marked so in a run nobody drives any more: it was cut short.
    case 'running': return running ? 'live' : 'todo'
    case 'awaiting': return running ? 'await' : 'todo'
    case 'done': return 'ok'
    case 'skipped': return run.skipReason === 'untaken' ? 'off' : 'ok'
    // A failure that went down its error link did not stop the run.
    case 'failed': return run.errorRouted ? 'off' : run.error?.startsWith(CUT_SHORT) ? 'todo' : 'bad'
    // Sent back: the gate keeps this status while the steps before it run again.
    case 'rejected': return running ? 'todo' : 'bad'
    // Aborted was cut short, so it is still to do: a run that was stopped
    // must never add up to a finished one.
    default: return 'todo'
  }
}

const isOver = (tone: FlowTone): boolean => tone === 'ok' || tone === 'bad' || tone === 'off'

function rowTone(steps: FlowStep[]): FlowTone {
  const has = (tone: FlowTone): boolean => steps.some((s) => s.tone === tone)
  if (has('bad')) return 'bad'
  if (has('await')) return 'await'
  if (has('live')) return 'live'
  if (has('todo')) return 'todo'
  return has('ok') ? 'ok' : 'off'
}

export function countSteps(steps: readonly FlowStep[]): FlowCounts {
  const out: FlowCounts = { bad: 0, await: 0, live: 0, todo: 0, ok: 0, off: 0 }
  for (const s of steps) out[s.tone]++
  return out
}

const time = (iso: string | undefined): number | null => {
  const ms = iso ? Date.parse(iso) : Number.NaN
  return Number.isFinite(ms) ? ms : null
}

function span(steps: FlowStep[]): { start: number | null; end: number | null } {
  const timed = steps.filter((s) => time(s.run?.startedAt) !== null)
  if (!timed.length) return { start: null, end: null }
  const ends = timed.map((s) => time(s.run?.endedAt))
  const open = timed.some((s, i) => ends[i] === null && !isOver(s.tone))
  const known = ends.filter((e): e is number => e !== null)
  return {
    start: Math.min(...timed.map((s) => time(s.run?.startedAt)!)),
    end: open || !known.length ? null : Math.max(...known),
  }
}

/** A layer's own name; the placeholder a fresh layer gets is not one. */
function layerName(stage: Stage | undefined): string {
  const raw = (stage?.title || stage?.shortTitle || '').trim()
  return /^Layer \d+$/.test(raw) ? '' : builtinTextForUi(raw)
}

export function flowRows(
  graph: PipelineGraph,
  nodes: Record<string, NodeRunState>,
  stages: Stage[] = [],
  running = true
): FlowRow[] {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]))
  const { layers } = layerGraph(graph)
  const named = stagesByLayer(layers, (id) => byId.get(id)?.kind, stages)
  const rows: FlowRow[] = []
  const rowOf = new Map<string, number>()
  const add = (key: string, step: number, lane: number, ids: string[], title: string): void => {
    const steps = ids.map((id) => ({ id, title: nodeTitle(byId.get(id)!), tone: toneOf(nodes[id], running), run: nodes[id] }))
    for (const id of ids) rowOf.set(id, rows.length)
    rows.push({ key, title, step, lane, steps, tone: rowTone(steps), top: [], bottom: [], ...span(steps) })
  }
  layers.forEach((ids, i) => {
    if (ids.length > MAX_LANES) add(`layer:${ids[0]}`, i + 1, 0, ids, layerName(named[i]))
    else ids.forEach((id, lane) => add(id, i + 1, lane, [id], nodeTitle(byId.get(id)!)))
  })

  const put = (list: FlowSegment[], from: number, to: number, on: boolean, round: boolean): void => {
    const same = list.find((s) => s.from === from && s.to === to && !!s.round === round)
    if (same) same.on ||= on
    else list.push({ from, to, on, ...(round ? { round } : {}) })
  }
  // An edge leaves its source lane right away when it heads outwards and joins
  // at its target when it heads back, so it runs in the outer lane between.
  for (const e of graph.edges) {
    if (!isForwardEdge(e)) continue
    const a = rowOf.get(e.from)
    const b = rowOf.get(e.to)
    if (a === undefined || b === undefined || b <= a) continue
    const on = isOver(toneOf(nodes[e.from], running)) && !['todo', 'off'].includes(toneOf(nodes[e.to], running))
    const from = rows[a].lane
    const to = rows[b].lane
    const passed = rows.slice(a + 1, b).map((r) => r.lane)
    // Never through another step's dot: that would read as a link to it.
    // ponytail: links that go round share one outer lane; a lane each if such
    // graphs turn out to be hard to read.
    const round = passed.includes(Math.max(from, to))
    const via = round ? Math.max(...passed) + 1 : Math.max(from, to)
    put(rows[a].bottom, from, via, on, round)
    for (let r = a + 1; r < b; r++) {
      put(rows[r].top, via, via, on, round)
      put(rows[r].bottom, via, via, on, round)
    }
    put(rows[b].top, via, to, on, round)
  }
  return rows
}

/** The row the run is at, a failed one included: the furthest one with
 *  something going on (a stage moved on by hand leaves earlier steps running),
 *  else the first still to do. Null past the end. */
export function currentRow(rows: readonly FlowRow[]): number | null {
  const busy = rows.findLastIndex((r) => r.tone === 'live' || r.tone === 'await' || r.tone === 'bad')
  const at = busy >= 0 ? busy : rows.findIndex((r) => r.tone === 'todo')
  return at < 0 ? null : at
}

const TICK_STEPS_MIN = [1, 2, 5, 10, 15, 30, 60, 120, 240, 480, 1440]

/** Axis marks in whole minutes, at most five. Under a minute: none. */
export function axisMinutes(totalMs: number): number[] {
  const minutes = totalMs / 60_000
  if (!(minutes >= 1)) return []
  const step = TICK_STEPS_MIN.find((s) => minutes / s <= 4.999) ?? Math.ceil(minutes / 4)
  return Array.from({ length: Math.floor(minutes / step) + 1 }, (_, i) => i * step)
}
