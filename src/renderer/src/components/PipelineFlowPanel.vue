<script setup lang="ts">
// Flow tab of the right panel: where this workspace's pipeline run is, as one
// narrow column. The headline says what needs attention, the graph below shows
// the steps with the links between them, and a wide layer is a block of cells
// instead of a list. With no run going it shows the last one, and how long each
// step took. Read-only apart from the controls the Pipeline Manager also has
// (gate decision, retry), which run the same UI commands.
import { computed, onScopeDispose, ref, watch, type FunctionalComponent } from 'vue'
import { useI18n } from 'vue-i18n'
import { executeCommand, invokeCommand } from '@navide/plugin-ui/shared'
import { useNotify, vTruncate } from '@navide/plugin-ui/foundation'
import type { useBackend } from '../composables/useBackend'
import { usePipelineRunState, type HostRun } from '../composables/usePipelineRunState'
import type { Stage } from '../data/stages'
import type { PipelineGraph } from '../lib/pipelineGraph'
import { builtinTextForUi } from '../lib/builtinPipelineText'
import { detailsAction, runErrorText } from '../lib/pipelineErrors'
import { axisMinutes, countSteps, currentRow, flowRows, type FlowRow, type FlowSegment, type FlowStep } from '../lib/pipelineFlow'
import { elapsedOf, formatElapsed, retryAction, runStatusKey } from './pipeline/pipelineEditorModel'

const props = defineProps<{
  backend: ReturnType<typeof useBackend>
  workspacePath: string
  pipelines?: readonly { id: string; name: string }[]
  hostRun?: HostRun | null
}>()
const emit = defineEmits<{ (e: 'open-manager', pipelineId?: string): void }>()
const { t } = useI18n()
const notify = useNotify()

const { run } = usePipelineRunState(props.backend, () => props.workspacePath, () => props.hostRun ?? null)
const pipelineId = computed(() => run.value.pipelineId)
const running = computed(() => run.value.state === 'running' && !run.value.interrupted)
/** This window drives the run, so it is the one that can decide its gates. */
const hosting = computed(() => props.hostRun?.state === 'running' && props.hostRun.workspacePath === props.workspacePath)

// ── Graph of the run's pipeline ──────────────────────────────────────────────
const graph = ref<PipelineGraph | null>(null)
const stages = ref<Stage[]>([])
const failed = ref(false)
interface GraphPayload { pipeline_id?: string; graph?: PipelineGraph; stages?: Stage[] }

async function loadGraph(): Promise<void> {
  const id = pipelineId.value
  failed.value = false
  if (!id) { graph.value = null; return }
  try {
    const resp = await props.backend.send<GraphPayload>('pipelines.graph.get', { pipeline_id: id })
    if (id !== pipelineId.value) return
    graph.value = resp.ok ? resp.payload?.graph ?? null : null
    stages.value = resp.payload?.stages ?? []
    // The last run's pipeline can be deleted since: nothing to show, and no retry would help.
    failed.value = !resp.ok && resp.error?.code !== 'PIPELINE_NOT_FOUND'
  } catch {
    if (id === pipelineId.value) failed.value = true
  }
}
watch(pipelineId, () => { graph.value = null; void loadGraph() }, { immediate: true })
const offGraph = props.backend.on('pipeline.graph_changed', (raw) => {
  const p = raw as GraphPayload
  if (p?.pipeline_id !== pipelineId.value || !p.graph) return
  graph.value = p.graph
  if (p.stages) stages.value = p.stages
})

const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | undefined
watch(running, (on) => {
  clearInterval(timer)
  now.value = Date.now()
  timer = on ? setInterval(() => { now.value = Date.now() }, 1000) : undefined
}, { immediate: true })
onScopeDispose(() => { offGraph(); clearInterval(timer) })
/** Time gone by since `from`. A component, so that each second redraws this
 *  text and not the whole column. */
const Elapsed: FunctionalComponent<{ from: number }> = (p) => formatElapsed(now.value - p.from)
Elapsed.props = ['from']

// ── What the column shows ────────────────────────────────────────────────────
const rows = computed(() =>
  graph.value && Object.keys(run.value.nodes).length ? flowRows(graph.value, run.value.nodes, stages.value, running.value) : []
)
const pipelineName = computed(() => {
  const name = props.pipelines?.find((p) => p.id === pipelineId.value)?.name
  return name ? builtinTextForUi(name) : pipelineId.value
})
const steps = computed(() => rows.value.flatMap((r) => r.steps))
const failures = computed(() => steps.value.filter((s) => s.tone === 'bad'))
const gate = computed(() => (running.value && hosting.value && run.value.gate ? steps.value.find((s) => s.id === run.value.gate) ?? null : null))
const at = computed(() => currentRow(rows.value))
const titleOf = (r: FlowRow): string => r.title || t('pipelineFlow.parallel', { count: r.steps.length })

const startedAt = computed(() => {
  const starts = rows.value.flatMap((r) => (r.start === null ? [] : [r.start]))
  return starts.length ? Math.min(...starts) : null
})
/** Moves every second of a run: only for what is drawn to scale. */
const bounds = computed(() => {
  const start = startedAt.value
  if (start === null) return null
  const end = running.value ? now.value : Math.max(start, ...rows.value.map((r) => r.end ?? r.start ?? start))
  return { start, total: end - start }
})
const finished = computed(() => {
  // The record decides; a step added to the pipeline since is not unfinished work.
  if (run.value.state === 'completed') return true
  return run.value.state !== 'running' && run.value.state !== 'aborted' && at.value === null
})
const longest = computed(() => {
  const timed = rows.value.filter((r) => r.start !== null && r.end !== null)
  return timed.length > 1 ? timed.reduce((a, b) => (b.end! - b.start! > a.end! - a.start! ? b : a)) : null
})

const headline = computed(() => {
  if (gate.value) return t('pipelineFlow.headline.gate', { name: gate.value.title })
  if (failures.value.length) {
    const inRow = rows.value.find((r) => r.tone === 'bad')!
    return failures.value.length === 1
      ? t('pipelineFlow.headline.failed-one', { name: failures.value[0].title })
      : inRow.steps.length > 1 && inRow.title && countSteps(inRow.steps).bad === failures.value.length
        ? t('pipelineFlow.headline.failed-in', { name: inRow.title, count: failures.value.length })
        : t('pipelineFlow.headline.failed-many', { count: failures.value.length })
  }
  if (finished.value) return t('pipelineFlow.headline.done')
  if (!running.value) return t('pipelineFlow.headline.stopped')
  if (startedAt.value === null) return t('pipelineFlow.empty-starting')
  if (at.value === null) return t('pipelineFlow.headline.finishing')
  const row = rows.value[at.value]
  // Waiting in another window: the decision is taken there, so no buttons here.
  if (row.tone === 'await') return t('pipelineFlow.headline.gate', { name: titleOf(row) })
  const beside = rows.value.filter((r) => r.step === row.step && (r.tone === 'live' || r.tone === 'todo')).flatMap((r) => r.steps)
  return !row.title || (beside.length > 1 && row.steps.length === 1)
    ? t('pipelineFlow.parallel', { count: beside.length || row.steps.length })
    : t('pipelineFlow.headline.running', { name: row.title })
})
/** Sentences are spaced apart, except after a full-width stop. */
const gap = (text: string): string => (text.endsWith('。') ? '' : ' ')
const subline = computed(() => {
  if (!rows.value.length) return ''
  // Counted as drawn, so the number can be checked against the column.
  const total = rows.value.length
  if (finished.value) {
    const base = t('pipelineFlow.sub.done', { total, time: formatElapsed(bounds.value?.total ?? Number.NaN) })
    return longest.value ? `${base}${gap(base)}${t('pipelineFlow.sub.longest', { name: titleOf(longest.value) })}` : base
  }
  if (at.value === null) return t('pipelineFlow.sub.total', { total })
  const row = rows.value[at.value]
  const base = t('pipelineFlow.sub.step', { n: at.value + 1, total })
  const more = row.steps.length > 1
    ? t('pipelineFlow.sub.passed', { ok: countSteps(row.steps).ok, count: row.steps.length })
    : row.tone === 'await' && !gate.value ? t('pipelineFlow.sub.gate-elsewhere') : ''
  return more ? `${base}${gap(base)}${more}` : base
})

// The time view answers "what took so long", which only a finished run can.
const picked = ref<'graph' | 'time' | null>(null)
const view = computed(() => picked.value ?? (finished.value ? 'time' : 'graph'))
watch([pipelineId, running], () => { picked.value = null })

const bar = (r: FlowRow): Record<string, string> | null => {
  const b = bounds.value
  if (!b || r.start === null || b.total <= 0) return null
  const pct = (ms: number): number => Math.min(100, Math.max(0, (ms / b.total) * 100))
  const left = pct(r.start - b.start)
  const width = pct((r.end ?? b.start + b.total) - r.start)
  return { left: `min(${left}%, calc(100% - 6px))`, width: `max(6px, ${Math.min(width, 100 - left)}%)` }
}
const ticks = computed(() => {
  const total = bounds.value?.total ?? 0
  return axisMinutes(total).map((m) => ({ m, left: `${((m * 60_000) / total) * 100}%` }))
})
const rowTime = (r: FlowRow): string => (r.start === null || r.end === null ? '' : formatElapsed(r.end - r.start))
/** Start of a row still going, whose time is counting. */
const since = (r: FlowRow): number | null => (running.value && r.end === null ? r.start : null)

// ── A wide layer: cells, its counts, and the failures spelled out ────────────
/** Past this many, the finished cells are only counted. */
const MAX_CELLS = 100
const cellsOf = (r: FlowRow): FlowStep[] => (r.steps.length > MAX_CELLS ? r.steps.filter((s) => s.tone !== 'ok') : r.steps)
const toggled = ref<Record<string, boolean>>({})
const isOpen = (r: FlowRow): boolean => r.steps.length > 1 && (toggled.value[r.key] ?? ['bad', 'live', 'await'].includes(r.tone))
function onRow(r: FlowRow): void {
  if (r.steps.length > 1) toggled.value = { ...toggled.value, [r.key]: !isOpen(r) }
  else openStep(r.steps[0].id)
}

// ── Connectors ───────────────────────────────────────────────────────────────
const ROW = 26
const LANE = 14
const x = (lane: number): number => 8 + lane * LANE
const gutter = computed(() => x(Math.max(0, ...rows.value.flatMap((r) => [...r.top, ...r.bottom].flatMap((s) => [s.from, s.to]).concat(r.lane)))) + 16)
const path = (s: FlowSegment, half: 'top' | 'bottom'): string => {
  const [a, b] = half === 'top' ? [0, ROW / 2] : [ROW / 2, ROW]
  const mid = (a + b) / 2
  return `M${x(s.from)} ${a}C${x(s.from)} ${mid} ${x(s.to)} ${mid} ${x(s.to)} ${b}`
}
/** Travelled links are drawn last, over the ones not taken. */
const segments = (r: FlowRow): { d: string; on: boolean; round?: boolean }[] =>
  [...r.top.map((s) => ({ ...s, d: path(s, 'top') })), ...r.bottom.map((s) => ({ ...s, d: path(s, 'bottom') }))]
    .sort((a, b) => Number(a.on) - Number(b.on))

// ── One step ─────────────────────────────────────────────────────────────────
const selectedId = ref('')
watch([() => props.workspacePath, pipelineId], () => { selectedId.value = ''; toggled.value = {} })
const root = ref<HTMLElement | null>(null)
function openStep(id: string): void {
  selectedId.value = id
  root.value?.scrollTo?.({ top: 0 })
}
const selected = computed(() => steps.value.find((s) => s.id === selectedId.value) ?? null)
const firstLine = (text: string | undefined): string => (text ?? '').trim().split('\n')[0]
const statusText = (s: FlowStep): string =>
  // A failure only in name (cut short by another step's) says so.
  t(`pipelineEditor.status.${!s.run ? 'pending' : s.tone === 'todo' && ['failed', 'running', 'awaiting'].includes(s.run.status) ? 'aborted' : runStatusKey(s.run)}`)
const reasonOf = (s: FlowStep): string => firstLine(s.run?.error) || firstLine(s.run?.summary) || statusText(s)
const nextFailure = computed(() => {
  const list = failures.value
  const i = list.findIndex((s) => s.id === selectedId.value)
  return i < 0 || list.length < 2 ? null : list[(i + 1) % list.length]
})
const facts = computed(() => {
  const s = selected.value
  if (!s) return []
  const out: [string, string][] = [[t('pipelineFlow.detail.status'), statusText(s)]]
  if ((s.run?.attempts ?? 0) > 1) out.push([t('pipelineFlow.detail.tries'), String(s.run!.attempts)])
  const took = formatElapsed(elapsedOf(s.run, now.value))
  if (took && (s.run?.endedAt || running.value)) out.push([t('pipelineFlow.detail.took'), took])
  return out
})
const output = computed(() => {
  const value = selected.value?.run?.output
  return value === undefined || value === null ? '' : typeof value === 'string' ? value : JSON.stringify(value, null, 2)
})
const canRetry = computed(() => {
  const status = selected.value?.run?.status
  return status === 'failed' || status === 'aborted' || (status === 'running' && !running.value)
})

const busy = ref(false)
async function command(id: string, args?: unknown): Promise<void> {
  if (busy.value) return
  busy.value = true
  try {
    const result = await invokeCommand(id, args)
    const label = (node: string): string => steps.value.find((s) => s.id === node)?.title ?? node
    if (!result.ok) notify.toast(runErrorText(t, result, label), { type: 'error', action: detailsAction(t, notify, result.error ?? '') })
  } finally {
    busy.value = false
  }
}
function retry(): void {
  if (!graph.value || !selected.value) return
  const nodeId = selected.value.id
  const action = retryAction(graph.value, run.value.nodes, nodeId)
  void command(`ui.pipeline.${action}`, action === 'restart_from' ? { nodeId } : undefined)
}
</script>

<template>
  <div ref="root" class="flow" data-test="pipeline-flow">
    <div v-if="!rows.length" class="empty">
      <template v-if="failed">
        <p class="empty-title">{{ t('pipelineFlow.load-failed') }}</p>
        <button class="btn" @click="loadGraph">{{ t('pipelineFlow.reload') }}</button>
      </template>
      <template v-else>
        <p class="empty-title">{{ t(running ? 'pipelineFlow.empty-starting' : 'pipelineFlow.empty-title') }}</p>
        <p v-if="!running" class="empty-hint">{{ t('pipelineFlow.empty-hint') }}</p>
        <button class="btn" @click="emit('open-manager', graph ? pipelineId : undefined)">{{ t('label.pipeline-manager') }}</button>
      </template>
    </div>

    <!-- One step -->
    <template v-else-if="selected">
      <div class="crumb">
        <button v-truncate class="link" data-test="flow-back" @click="selectedId = ''"><span aria-hidden="true">‹</span> {{ pipelineName }}</button>
      </div>
      <h3 v-truncate class="headline" :class="{ long: reasonOf(selected).length > 60 }">{{ reasonOf(selected) }}</h3>
      <p class="sub">{{ selected.title }}</p>
      <dl class="facts">
        <template v-for="[k, v] in facts" :key="k"><dt>{{ k }}</dt><dd>{{ v }}</dd></template>
      </dl>
      <div class="acts">
        <button v-if="canRetry" class="btn primary" data-test="flow-retry" :disabled="running || busy" @click="retry">{{ t('pipelineFlow.retry') }}</button>
        <button v-if="running && selected.run?.paneId" class="btn" @click="executeCommand('ui.pane.focus', { paneId: selected.run.paneId })">{{ t('pipelineFlow.open-pane') }}</button>
        <button class="btn" @click="emit('open-manager', pipelineId)">{{ t('pipelineFlow.open-graph') }}</button>
      </div>
      <p v-if="canRetry && running" class="hint">{{ t('pipelineFlow.retry-wait') }}</p>
      <template v-if="selected.run?.error && selected.run.error.trim() !== reasonOf(selected)">
        <h4>{{ t('pipelineFlow.detail.error') }}</h4><pre>{{ selected.run.error }}</pre>
      </template>
      <template v-if="output"><h4>{{ t('pipelineFlow.detail.output') }}</h4><pre>{{ output }}</pre></template>
      <template v-if="selected.run?.summary && selected.run.summary.trim() !== reasonOf(selected)">
        <h4>{{ t('pipelineFlow.detail.summary') }}</h4><pre class="prose">{{ selected.run.summary }}</pre>
      </template>
      <button v-if="nextFailure" class="item next" data-test="flow-next" @click="openStep(nextFailure.id)">
        <span><small>{{ t('pipelineFlow.next-failure') }}</small>{{ nextFailure.title }}</span><i aria-hidden="true">›</i>
      </button>
    </template>

    <!-- The run -->
    <template v-else>
      <div class="crumb"><span v-truncate class="name">{{ pipelineName }}</span><time v-if="startedAt !== null"><Elapsed v-if="running" :from="startedAt" /><template v-else>{{ formatElapsed(bounds!.total) }}</template></time></div>
      <h3 v-truncate class="headline" data-test="flow-headline" role="status">{{ headline }}</h3>
      <p class="sub">{{ subline }}</p>
      <div v-if="gate" class="acts">
        <button class="btn primary" data-test="flow-approve" :disabled="busy" @click="command('ui.pipeline.gate_pass', { nodeId: gate.id })">{{ t('pipelineEditor.gate.approve') }}</button>
        <button class="btn" data-test="flow-reject" :disabled="busy" @click="command('ui.pipeline.gate_reject', { nodeId: gate.id, comment: '', confirm: true })">{{ t('pipelineEditor.gate.reject') }}</button>
      </div>
      <div class="bar">
        <div class="switch" role="group" :aria-label="t('pipelineFlow.view')">
          <button v-for="v in (['graph', 'time'] as const)" :key="v" :class="{ on: view === v }" :aria-pressed="view === v" @click="picked = v">{{ t(`pipelineFlow.view-${v}`) }}</button>
        </div>
        <button v-truncate class="link" data-test="flow-open-graph" @click="emit('open-manager', pipelineId)">{{ t('pipelineFlow.open-graph') }}</button>
      </div>

      <ol v-if="view === 'graph'" class="graph" data-test="flow-graph">
        <li v-for="r in rows" :key="r.key" :class="`is-${r.tone}`">
          <button class="row" :style="{ paddingLeft: `${gutter}px` }" :aria-expanded="r.steps.length > 1 ? isOpen(r) : undefined" @click="onRow(r)">
            <svg :width="gutter" :height="ROW" aria-hidden="true">
              <path v-for="(s, i) in segments(r)" :key="i" :d="s.d" class="edge" :class="{ on: s.on, round: s.round }" />
              <circle :cx="x(r.lane)" :cy="ROW / 2" :r="r.tone === 'bad' || r.tone === 'live' || r.tone === 'await' ? 7 : 4.5" class="dot" />
              <path v-if="r.tone === 'bad'" class="mark" :d="`m${x(r.lane) - 2.5} ${ROW / 2 - 2.5} 5 5m0-5-5 5`" />
              <circle v-else-if="r.tone === 'live'" class="core" :cx="x(r.lane)" :cy="ROW / 2" r="2.5" />
              <path v-else-if="r.tone === 'await'" class="mark" :d="`M${x(r.lane) - 1.75} ${ROW / 2 - 2.5}v5m3.500-5v5`" />
            </svg>
            <span v-truncate class="row-title">{{ titleOf(r) }}</span>
            <span v-if="r.steps.length > 1 && r.title && !isOpen(r)" class="row-count">{{ r.steps.length }}</span>
            <time><Elapsed v-if="since(r) !== null" :from="since(r)!" /><template v-else>{{ rowTime(r) }}</template></time>
            <span class="sr">{{ r.steps.length > 1 ? '' : statusText(r.steps[0]) }}</span>
          </button>
          <div v-if="isOpen(r)" class="block" :style="{ paddingLeft: `${gutter}px` }">
            <span v-for="(s, i) in r.bottom" :key="i" class="rail" :class="{ on: s.on, round: s.round }" :style="{ left: `${x(s.to) - 1}px` }" />
            <div class="cells">
              <button
                v-for="s in cellsOf(r)" :key="s.id" class="cell" :class="`is-${s.tone}`" :data-step="s.id"
                :title="`${s.title} · ${statusText(s)}`" :aria-label="`${s.title} · ${statusText(s)}`" @click="openStep(s.id)"
              >
                <svg v-if="s.tone === 'bad'" viewBox="0 0 12 12" aria-hidden="true"><path d="m3 3 6 6m0-6-6 6" /></svg>
                <svg v-else-if="s.tone === 'ok'" viewBox="0 0 12 12" aria-hidden="true"><path d="m2.500 6.300 2.300 2.300 4.700-5" /></svg>
                <svg v-else-if="s.tone === 'off'" viewBox="0 0 12 12" aria-hidden="true"><path d="M3.500 6h5" /></svg>
              </button>
            </div>
            <p class="key">
              <template v-for="(n, k) in countSteps(r.steps)" :key="k">
                <span v-if="n" :class="`is-${k}`">
                  <svg v-if="k === 'bad'" viewBox="0 0 12 12" aria-hidden="true"><path d="m3 3 6 6m0-6-6 6" /></svg>
                  <svg v-else-if="k === 'ok'" viewBox="0 0 12 12" aria-hidden="true"><path d="m2.500 6.300 2.300 2.300 4.700-5" /></svg>
                  <svg v-else-if="k === 'off'" viewBox="0 0 12 12" aria-hidden="true"><path d="M3.500 6h5" /></svg>
                  <i v-else aria-hidden="true" />{{ t(`pipelineFlow.count.${k}`, { n }) }}
                </span>
              </template>
            </p>
            <button v-for="s in r.steps.filter((x) => x.tone === 'bad')" :key="s.id" class="item" data-test="flow-failure" @click="openStep(s.id)">
              <span><b v-truncate>{{ s.title }}</b><em v-truncate>{{ reasonOf(s) }}</em></span><i aria-hidden="true">›</i>
            </button>
          </div>
        </li>
      </ol>

      <ol v-else class="times" data-test="flow-times">
        <li v-if="ticks.length" class="axis" aria-hidden="true">
          <span /><span class="track"><i v-for="k in ticks" :key="k.m" :style="{ left: k.left }">{{ k.m }}</i></span><time>{{ t('pipelineFlow.minutes') }}</time>
        </li>
        <li v-for="r in rows" :key="r.key" :class="[`is-${r.tone}`, { longest: finished && r === longest }]">
          <button class="time-row" @click="r.steps.length > 1 ? (picked = 'graph', toggled = { ...toggled, [r.key]: true }) : openStep(r.steps[0].id)">
            <span v-truncate class="row-title">{{ titleOf(r) }}</span>
            <span class="track"><i v-for="k in ticks" :key="k.m" :style="{ left: k.left }" /><u v-if="bar(r)" :style="bar(r)!" /></span>
            <time><Elapsed v-if="since(r) !== null" :from="since(r)!" /><template v-else>{{ rowTime(r) }}</template></time>
          </button>
        </li>
      </ol>
    </template>
  </div>
</template>

<style scoped>
.flow { box-sizing: border-box; flex: 1; min-height: 0; overflow: hidden auto; padding: var(--space-4); font-size: var(--font-sm); line-height: var(--lh-base); color: var(--text-primary); }
button { font: inherit; color: inherit; background: none; border: 0; padding: 0; text-align: left; cursor: pointer; }
button:focus-visible { outline: 2px solid var(--accent-focus); outline-offset: 1px; border-radius: var(--radius-xs); }
button:disabled { cursor: default; opacity: 0.5; }
time { font-size: var(--font-xs); font-weight: 400; color: var(--text-secondary); font-variant-numeric: tabular-nums; white-space: nowrap; }
ol { list-style: none; margin: 0; padding: 0; }
h4 { margin: var(--space-5) 0 var(--space-2); font-size: var(--font-xs); font-weight: 600; color: var(--text-secondary); }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }

.crumb { display: flex; justify-content: space-between; gap: var(--space-2); margin-bottom: var(--space-3); font-size: var(--font-xs); }
.name, .crumb .link { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.link { color: var(--accent-fg); font-size: var(--font-xs); }
.link:hover { text-decoration: underline; }
.headline { margin: 0; font-size: var(--font-title); line-height: var(--lh-tight); font-weight: 600; color: var(--text-bright); overflow-wrap: anywhere; text-wrap: balance; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 5; overflow: hidden; }
.headline.long { font-size: var(--font-row-title); }
.sub, .hint { margin: var(--space-1) 0 0; color: var(--text-secondary); overflow-wrap: anywhere; text-wrap: balance; }
.hint { margin-top: var(--space-2); font-size: var(--font-xs); }
.acts { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-top: var(--space-4); }
.btn { min-height: 32px; padding: 0 14px; border: 1px solid var(--border-default); border-radius: var(--radius-control); font-weight: 600; }
.btn:hover:not(:disabled) { background: var(--bg-hover); }
.btn.primary { background: var(--accent-emphasis); border-color: transparent; color: var(--text-on-emphasis); }
.btn.primary:hover:not(:disabled) { background: var(--accent-bright); }
.bar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: var(--space-2); margin: var(--space-4) 0 var(--space-3); }
.switch { display: flex; gap: var(--space-3); font-size: var(--font-xs); color: var(--text-secondary); }
.switch button { padding: 2px 0; border-bottom: 2px solid transparent; }
.switch button:hover { color: var(--text-primary); }
.switch .on { color: var(--text-bright); font-weight: 600; border-bottom-color: var(--accent-emphasis); }

.row, .time-row { position: relative; display: flex; align-items: center; gap: var(--space-2); width: 100%; height: 26px; border-radius: var(--radius-xs); }
.row:hover, .time-row:hover { background: var(--bg-hover-faint); }
.row svg { position: absolute; left: 0; top: 0; overflow: visible; fill: none; stroke-width: 2; stroke-linecap: round; }
.row-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.row-count { font-size: var(--font-2xs); color: var(--text-secondary); padding: 0 6px; border-radius: var(--radius-pill); background: var(--bg-muted); }
.edge { stroke: var(--border-default); }
.edge.on { stroke: var(--success-emphasis); }
.edge.round { stroke-dasharray: 1 4; }
.dot { fill: var(--bg-base); stroke: var(--text-disabled); }
.mark { stroke: var(--text-on-emphasis); stroke-width: 1.5; }
.core { fill: var(--text-on-emphasis); }
.is-ok > .row .dot { fill: var(--success-emphasis); stroke: var(--bg-base); }
.is-bad > .row .dot { fill: var(--danger-emphasis); stroke: var(--bg-base); }
.is-live > .row .dot { fill: var(--accent-emphasis); stroke: var(--bg-base); }
.is-await > .row .dot { fill: var(--attention-emphasis); stroke: var(--bg-base); }
.is-todo > .row, .is-off > .row { color: var(--text-secondary); }
.is-bad > .row, .is-live > .row, .is-await > .row { color: var(--text-bright); font-weight: 600; }

.block { position: relative; padding-top: var(--space-1); padding-bottom: var(--space-2); }
.rail { position: absolute; top: 0; bottom: 0; width: 2px; background: var(--border-default); }
.rail.on { background: var(--success-emphasis); }
.rail.round { opacity: 0.6; }
.cells { display: grid; grid-template-columns: repeat(auto-fill, minmax(20px, 1fr)); gap: var(--space-1); }
.cell { aspect-ratio: 1; display: grid; place-items: center; border-radius: var(--radius-sm); background: var(--bg-subtle); }
.cell:hover { box-shadow: inset 0 0 0 1px var(--border-strong); }
.cell svg, .key svg { width: 12px; height: 12px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.cell.is-ok { background: color-mix(in srgb, var(--success-emphasis) 32%, var(--bg-base)); color: var(--success-bright); }
.cell.is-bad { background: var(--danger-emphasis); color: var(--text-on-emphasis); }
.cell.is-off { color: var(--text-muted); }
.key i { flex: none; }
.cell.is-live::after, .key .is-live i { content: ''; width: 5px; height: 5px; border-radius: 50%; background: var(--accent-focus); }
.cell.is-await::after, .key .is-await i { content: ''; width: 6px; height: 6px; background: var(--attention-fg); transform: rotate(45deg); }
.cell.is-todo::after, .key .is-todo i { content: ''; width: 5px; height: 5px; border-radius: 50%; border: 1px solid var(--text-muted); }
.key { display: flex; flex-wrap: wrap; gap: 2px var(--space-3); margin: 10px 0; font-size: var(--font-xs); color: var(--text-secondary); }
.key span { display: flex; align-items: center; gap: 5px; min-width: 0; }
.key svg { flex: none; }
.key .is-bad svg { color: var(--danger-fg); }
.key .is-ok svg { color: var(--success-fg); }

.item { display: flex; justify-content: space-between; align-items: center; gap: var(--space-2); width: 100%; padding: var(--space-2) 0; border-top: 1px solid var(--border-muted); }
.item:hover { background: var(--bg-hover-faint); }
.item span { min-width: 0; }
.item b, .item em { display: block; font-style: normal; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.item b, .item.next { font-weight: 600; color: var(--text-bright); }
.item em, .item small { font-size: var(--font-xs); font-weight: 400; color: var(--text-secondary); }
.item small { display: block; }
.item i { font-style: normal; color: var(--text-secondary); font-size: var(--font-row-title); }
.item.next { margin-top: var(--space-5); padding-top: var(--space-3); }

.graph, .times { container-type: inline-size; }
.times li { --row-h: 34px; }
.axis, .time-row { display: grid; grid-template-columns: minmax(48px, 30%) 1fr minmax(36px, auto); gap: var(--space-3); align-items: center; }
.time-row { height: var(--row-h); }
.axis { height: 20px; font-size: var(--font-2xs); color: var(--text-secondary); }
.axis time { font-size: inherit; color: inherit; }
.time-row time, .axis time { text-align: right; }
.track { position: relative; height: 100%; }
.track i { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--border-muted); }
.axis .track i { width: auto; background: none; font-style: normal; transform: translateX(-50%); }
.track u { position: absolute; top: calc(50% - 5px); height: 10px; border-radius: 3px; background: var(--success-emphasis); }
.is-live .track u { background: var(--accent-emphasis); }
.is-bad .track u { background: var(--danger-emphasis); }
.is-await .track u { background: var(--attention-emphasis); }
.is-off .track u { background: var(--text-disabled); }
.longest .track u { background: var(--success-fg); }
.longest .row-title { font-weight: 600; color: var(--text-bright); }

/* Little room: the names come first. The time view still has every duration. */
@container (max-width: 220px) {
  .row time { display: none; }
  .axis, .time-row { grid-template-columns: 1fr 36px auto; gap: var(--space-2); }
  .axis .track i:not(:first-child, :last-child) { display: none; }
}

.facts { display: grid; grid-template-columns: auto 1fr; gap: var(--space-2) var(--space-4); margin: var(--space-5) 0 0; }
dt { color: var(--text-secondary); }
dd { margin: 0; overflow-wrap: anywhere; }
pre { margin: 0; max-height: 280px; overflow: auto; padding: 10px 12px; border-radius: var(--radius-md); background: var(--bg-subtle); font: var(--font-xs)/1.6 var(--font-mono); white-space: pre-wrap; overflow-wrap: anywhere; }
pre.prose { font-family: inherit; }
.empty { display: grid; justify-items: center; gap: var(--space-2); padding: var(--space-8) var(--space-2); text-align: center; }
.empty p { margin: 0; }
.empty-title { font-size: var(--font-row-title); font-weight: 600; color: var(--text-bright); }
.empty-hint { color: var(--text-secondary); margin-bottom: var(--space-2) !important; }
</style>
