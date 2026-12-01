<script setup lang="ts">
// Model arena, answer mode ("Ask several", plan c2c210): the side-by-side
// board. One card per answerer, filled as each pane's turn ends (App.vue
// listens for arena.answer_update and polls arena.status for tokens and
// time); this component only draws the run and asks.
import { computed, ref, watch } from 'vue'
import type { AgentSpec } from '@navide/plugin-shell'
import { useDialogFocus } from '../composables/useDialogFocus'
import ArenaAnswererPicker, { type ArenaPick } from './ArenaAnswererPicker.vue'
import type { ArenaOpenPane } from './ArenaStartDialog.vue'
import {
  answerDiff,
  answerPreview,
  answerProgress,
  answerVotes,
  formatElapsed,
  reviewPromptText,
  type ArenaAnswerCandidate,
  type ArenaAnswerExtra,
  type ArenaAnswerRun,
  type ArenaAnswerStatusReply,
  type ArenaCompareRow,
  type ArenaEstimate,
  type AdoptDest,
} from '../lib/arena'

const props = defineProps<{
  open: boolean
  runs: readonly ArenaAnswerRun[]
  runId: string
  status: ArenaAnswerStatusReply | null
  /** A pane with this id is open in the window. */
  paneAlive: (paneId: string) => boolean
  agentSpecs?: readonly AgentSpec[]
  openPanes?: readonly ArenaOpenPane[]
  /** arena.estimate, for a judge's or merger's extra cost before it is asked. */
  estimate?: (payload: Record<string, unknown>) => Promise<ArenaEstimate | null>
  /** Why the last judge / merge request was refused ('' = none). */
  error?: string
  /** The code arena is switched on: "turn into a code arena" is offered. */
  codeEnabled?: boolean
  /** Panes this run opened that are still open (lib/arena releasablePanes). */
  releasable?: readonly { id: string; paneId: string; name: string }[]
  /** The open pane of this run's workspace the question came from, or null. */
  sourcePane?: { id: string; name: string } | null
}>()
const emit = defineEmits<{
  close: []
  'select-run': [runId: string]
  'focus-pane': [paneId: string]
  stop: [runId: string, candidate: string]
  'stop-all': [runId: string]
  /** "Use this one" to a destination; `pick` names the pane for 'new-pane'. */
  adopt: [runId: string, candidate: string, text: string, dest: AdoptDest, pick: ArenaPick | null]
  /** Release these panes the run opened, and close the run. */
  cleanup: [runId: string, paneIds: string[]]
  /** The user's thumbs-up on an answer, on or off. */
  vote: [runId: string, candidate: string, on: boolean]
  'save-compare': [runId: string, rows: ArenaCompareRow[]]
  /** Ask a judge pane to pick one; ask a merger pane to combine them. */
  judge: [runId: string, pick: ArenaPick]
  merge: [runId: string, pick: ArenaPick, instruction: string]
}>()

type Tab = 'answers' | 'compare' | 'merge'
const tab = ref<Tab>('answers')

const run = computed<ArenaAnswerRun | null>(() =>
  props.status?.run.id === props.runId ? props.status.run : (props.runs.find((r) => r.id === props.runId) ?? null)
)
const progress = computed(() => (run.value ? answerProgress(run.value) : { finished: 0, done: 0, total: 0 }))
const totalTokens = computed(() => (props.status?.run.id === props.runId ? props.status.candidates.reduce((n, c) => n + c.tokens, 0) : 0))
const expanded = ref<Record<string, boolean>>({})
const copied = ref('')

function stat(cid: string) {
  return props.status?.run.id === props.runId ? props.status.candidates.find((c) => c.id === cid) : undefined
}
function tokensOf(cand: ArenaAnswerCandidate): number {
  return stat(cand.id)?.tokens ?? cand.tokens
}
function elapsedOf(cand: ArenaAnswerCandidate): number {
  const s = stat(cand.id)
  if (s) return s.elapsed_s
  return cand.started_at ? Math.max(0, (cand.finished_at || Date.now() / 1000) - cand.started_at) : 0
}
function preview(cand: ArenaAnswerCandidate) {
  return expanded.value[cand.id] ? { text: cand.answer, more: false } : answerPreview(cand.answer)
}
function statusKey(cand: ArenaAnswerCandidate): string {
  if (cand.status === 'failed' && cand.stopped) return `arena.state.stopped-${cand.stopped}`
  return `arena.answer.status.${cand.status}`
}

const votes = computed(() => (run.value ? answerVotes(run.value) : {}))
const done = computed(() => run.value?.candidates.filter((c) => c.status === 'done') ?? [])
const labelOf = (c: { model: string; agent: string }): string => c.model || c.agent

// ── Compare tab ─────────────────────────────────────────────────────────
const left = ref('')
const right = ref('')
watch(done, (list) => {
  if (!list.some((c) => c.id === left.value)) left.value = list[0]?.id ?? ''
  if (!list.some((c) => c.id === right.value) || right.value === left.value) right.value = list.find((c) => c.id !== left.value)?.id ?? ''
}, { immediate: true })
const diff = computed(() => {
  const a = done.value.find((c) => c.id === left.value)
  const b = done.value.find((c) => c.id === right.value)
  return a && b ? answerDiff(a.answer, b.answer) : []
})
const rows = ref<ArenaCompareRow[]>([])
const rowsDirty = ref(false)
watch(() => [props.runId, run.value?.compare_rows] as const, () => {
  if (rowsDirty.value) return
  rows.value = (run.value?.compare_rows ?? []).map((r) => ({ label: r.label, cells: { ...r.cells } }))
}, { immediate: true })
function addRow(): void {
  rows.value.push({ label: '', cells: {} })
  rowsDirty.value = true
}
function removeRow(i: number): void {
  rows.value.splice(i, 1)
  rowsDirty.value = true
}
function saveRows(): void {
  if (!run.value) return
  emit('save-compare', run.value.id, rows.value)
  rowsDirty.value = false
}
function statOf(cid: string) {
  return stat(cid)
}

// ── Judge / merge ───────────────────────────────────────────────────────
const firstAgent = computed(() => props.agentSpecs?.find((s) => s.agentKey !== 'terminal')?.agentKey ?? 'claude')
const judgePick = ref<ArenaPick>({ agent: '', model: '', paneId: '' })
const mergePick = ref<ArenaPick>({ agent: '', model: '', paneId: '' })
const instruction = ref('')
watch(firstAgent, (a) => {
  if (!judgePick.value.agent) judgePick.value = { ...judgePick.value, agent: a }
  if (!mergePick.value.agent) mergePick.value = { ...mergePick.value, agent: a }
}, { immediate: true })
const judgeEst = ref<ArenaEstimate | null>(null)
const mergeEst = ref<ArenaEstimate | null>(null)
async function estimateFor(pick: ArenaPick, extra = ''): Promise<ArenaEstimate | null> {
  if (!props.estimate || !run.value) return null
  return props.estimate({ task: reviewPromptText(run.value, extra), budget_usd: 0, candidates: [{ agent: pick.agent, model: pick.model, account: '' }] })
}
let estTimer = 0
watch([tab, judgePick, mergePick, instruction, () => done.value.length], () => {
  window.clearTimeout(estTimer)
  estTimer = window.setTimeout(async () => {
    if (tab.value === 'compare') judgeEst.value = await estimateFor(judgePick.value)
    if (tab.value === 'merge') mergeEst.value = await estimateFor(mergePick.value, instruction.value)
  }, 400)
}, { deep: true })
const estText = (e: ArenaEstimate | null): string => {
  const row = e?.candidates[0]
  if (!row) return ''
  const usd = row.usd == null ? '—' : `US$ ${row.usd.toFixed(3)}`
  return `${(row.input_tokens + row.output_tokens).toLocaleString()} · ${usd}`
}
const canReview = computed(() => done.value.length >= 2)
function askJudge(): void {
  adoptedFrom.value = ''
  if (run.value && canReview.value) emit('judge', run.value.id, { ...judgePick.value })
}
function askMerge(): void {
  adoptedFrom.value = ''
  if (run.value && canReview.value) emit('merge', run.value.id, { ...mergePick.value }, instruction.value.trim())
}
function voteLabel(j: ArenaAnswerExtra): string {
  const c = run.value?.candidates.find((x) => x.id === j.vote)
  return c ? `${c.id} · ${labelOf(c)}` : ''
}
function extraStatusKey(x: ArenaAnswerExtra): string {
  if (x.status === 'failed' && x.stopped) return `arena.state.stopped-${x.stopped}`
  return `arena.answer.status.${x.status}`
}

// ── Adopt (P4): pick a destination, see what goes, confirm ──────────────
const adopting = ref<{ id: string; text: string } | null>(null)
const adoptDest = ref<AdoptDest>('copy')
const adoptPick = ref<ArenaPick>({ agent: '', model: '', paneId: '' })
// The answer last sent on: a refused adopt shows `error` on its card.
const adoptedFrom = ref('')
const sourceLive = computed(() => !!props.sourcePane && props.sourcePane.id === run.value?.source_pane_id)
const destinations = computed<AdoptDest[]>(() => [
  'copy',
  ...(sourceLive.value ? ['source' as const] : []),
  'new-pane',
  'plan',
  ...(props.codeEnabled ? ['code-arena' as const] : []),
])
function adopt(cand: ArenaAnswerCandidate | ArenaAnswerExtra): void {
  if (!run.value || !cand.answer) return
  adopting.value = { id: cand.id, text: cand.answer }
  // Nothing goes to another pane unless the user picks it, seeing its name.
  adoptDest.value = 'copy'
  adoptPick.value = { agent: firstAgent.value, model: '', paneId: '' }
}
function confirmAdopt(): void {
  const a = adopting.value
  if (!run.value || !a) return
  emit('adopt', run.value.id, a.id, a.text, adoptDest.value, adoptDest.value === 'new-pane' ? { ...adoptPick.value } : null)
  copied.value = a.id
  adoptedFrom.value = a.id
  window.setTimeout(() => { if (copied.value === a.id) copied.value = '' }, 2000)
  adopting.value = null
  if (adoptDest.value !== 'code-arena' && (props.releasable?.length ?? 0) > 0) openCleanup()
}

// ── Clean up (P4): release the panes this run opened ────────────────────
const cleanupOpen = ref(false)
const releasePick = ref<Record<string, boolean>>({})
function openCleanup(): void {
  releasePick.value = Object.fromEntries((props.releasable ?? []).map((r) => [r.paneId, true]))
  cleanupOpen.value = true
}
function confirmCleanup(): void {
  if (!run.value) return
  emit('cleanup', run.value.id, Object.entries(releasePick.value).filter(([, on]) => on).map(([id]) => id))
  cleanupOpen.value = false
}

const root = ref<HTMLElement | null>(null)
useDialogFocus(root)
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="answer-board nv-modal-overlay" @click.self="emit('close')" @keydown.esc="emit('close')">
      <section ref="root" class="ab-card nv-modal-shell" role="dialog" aria-modal="true" :aria-label="$t('arena.answer.board-title')" data-testid="arena-answer-board">
        <header class="hdr">
          <h2>{{ $t('arena.answer.board-title') }}</h2>
          <select v-if="runs.length > 1" :value="runId" :aria-label="$t('arena.panel.run')" @change="emit('select-run', ($event.target as HTMLSelectElement).value)">
            <option v-for="r in runs" :key="r.id" :value="r.id">{{ r.id }} · {{ r.task.slice(0, 40) }}</option>
          </select>
          <button v-if="run && run.state !== 'closed'" class="ghost small" data-testid="arena-answer-cleanup" @click="openCleanup">{{ $t('arena.answer.cleanup') }}</button>
          <button class="x" :aria-label="$t('action.close')" @click="emit('close')">✕</button>
        </header>

        <section v-if="run && adopting" class="adopt" data-testid="arena-answer-adopt-panel">
          <h3>{{ $t('arena.answer.adopt-title', { id: adopting.id }) }}</h3>
          <pre class="preview">{{ adopting.text }}</pre>
          <div class="dests" role="radiogroup" :aria-label="$t('arena.answer.adopt-where')">
            <label v-for="d in destinations" :key="d" :data-testid="`arena-adopt-${d}`">
              <input v-model="adoptDest" type="radio" :value="d" /> {{ $t(`arena.answer.dest.${d}`) }}<template v-if="d === 'source' && sourcePane">（{{ sourcePane.name }}）</template>
            </label>
          </div>
          <ArenaAnswererPicker v-if="adoptDest === 'new-pane'" v-model="adoptPick" :agent-specs="agentSpecs ?? []" :open-panes="openPanes ?? []" id-prefix="arena-adopt" />
          <p class="muted">{{ $t(`arena.answer.dest-hint.${adoptDest}`) }}</p>
          <div class="row-acts">
            <button class="ghost" @click="adopting = null">{{ $t('action.cancel') }}</button>
            <button class="ghost primary" data-testid="arena-adopt-confirm" @click="confirmAdopt">{{ $t('arena.answer.adopt-confirm') }}</button>
          </div>
        </section>

        <section v-if="run && cleanupOpen" class="adopt" data-testid="arena-answer-cleanup-panel">
          <h3>{{ $t('arena.answer.cleanup-title') }}</h3>
          <p class="muted">{{ $t('arena.answer.cleanup-hint') }}</p>
          <label v-for="r in releasable ?? []" :key="r.paneId" class="rel">
            <input v-model="releasePick[r.paneId]" type="checkbox" /> {{ r.id }} · <span v-truncate class="rel-name">{{ r.name }}</span>
          </label>
          <p v-if="!(releasable ?? []).length" class="muted">{{ $t('arena.answer.cleanup-none') }}</p>
          <div class="row-acts">
            <button class="ghost" @click="cleanupOpen = false">{{ $t('arena.answer.cleanup-later') }}</button>
            <button class="ghost primary" data-testid="arena-cleanup-confirm" @click="confirmCleanup">{{ $t('arena.answer.cleanup-go') }}</button>
          </div>
        </section>

        <template v-if="run">
          <nav class="tabs" role="tablist">
            <button role="tab" :aria-selected="tab === 'answers'" :class="{ on: tab === 'answers' }" @click="tab = 'answers'">{{ $t('arena.answer.tab-answers') }}</button>
            <button role="tab" :aria-selected="tab === 'compare'" :class="{ on: tab === 'compare' }" data-testid="arena-answer-tab-compare" @click="tab = 'compare'">{{ $t('arena.answer.tab-compare') }}</button>
            <button role="tab" :aria-selected="tab === 'merge'" :class="{ on: tab === 'merge' }" data-testid="arena-answer-tab-merge" @click="tab = 'merge'">{{ $t('arena.answer.tab-merge') }}</button>
          </nav>
          <p v-if="error && tab !== 'answers'" class="err" role="alert">{{ error }}</p>
          <div class="bar" data-testid="arena-answer-bar">
            <div class="q" :title="run.task">{{ run.task }}</div>
            <div class="meta">
              <span data-testid="arena-answer-progress">{{ $t('arena.answer.progress', { done: progress.finished, total: progress.total }) }}</span>
              <span>{{ $t('arena.answer.total-tokens', { n: totalTokens.toLocaleString() }) }}</span>
              <span>{{ $t('arena.panel.elapsed', { t: formatElapsed(status?.run.id === run.id ? status.elapsed_s : 0) }) }}</span>
              <span class="state">{{ $t(`arena.answer.run-state.${run.state}`) }}</span>
              <button v-if="run.state === 'running'" class="ghost small" data-testid="arena-answer-stop-all" @click="emit('stop-all', run.id)">{{ $t('arena.action.stop-all') }}</button>
            </div>
          </div>

          <div v-if="tab === 'answers'" class="cards" :style="{ '--cols': Math.min(run.candidates.length, 4) }">
            <article v-for="cand in run.candidates" :key="cand.id" class="card" :class="`st-${cand.status}`" data-testid="arena-answer-card">
              <header class="ch">
                <span class="cid">{{ cand.id }}</span>
                <span class="who" v-truncate>{{ cand.model || $t('arena.col.default-model', { cli: cand.agent }) }}</span>
                <span v-if="!cand.owned" class="tag">{{ $t('arena.answer.borrowed') }}</span>
                <span v-if="votes[cand.id]?.judges" class="tag judged" data-testid="arena-answer-judge-votes">{{ $t('arena.answer.judge-votes', { n: votes[cand.id].judges }) }}</span>
                <span class="st" data-testid="arena-answer-status">{{ $t(statusKey(cand)) }}</span>
              </header>
              <div class="body">
                <pre v-if="cand.status === 'done'" class="text" data-testid="arena-answer-text">{{ preview(cand).text }}</pre>
                <p v-else-if="cand.status === 'failed'" class="err">{{ cand.error || $t('arena.answer.no-answer') }}</p>
                <p v-else class="muted">{{ cand.status === 'answering' ? $t('arena.answer.waiting') : $t('arena.answer.queued-hint') }}</p>
                <button v-if="cand.status === 'done' && (preview(cand).more || expanded[cand.id])" class="ghost small" @click="expanded[cand.id] = !expanded[cand.id]">
                  {{ expanded[cand.id] ? $t('arena.answer.collapse') : $t('arena.answer.expand') }}
                </button>
              </div>
              <footer class="cf">
                <span class="muted">
                  {{ $t('arena.answer.card-meta', { tokens: tokensOf(cand).toLocaleString(), t: formatElapsed(elapsedOf(cand)) }) }}
                  <template v-if="cand.est_tokens">· {{ $t('arena.answer.card-estimate', { tokens: cand.est_tokens.toLocaleString() }) }}</template>
                </span>
                <span class="acts">
                  <button v-if="cand.pane_id && paneAlive(cand.pane_id)" class="ghost small" @click="emit('focus-pane', cand.pane_id)">{{ $t('arena.answer.show-pane') }}</button>
                  <button v-if="cand.status === 'queued' || cand.status === 'answering'" class="ghost small" @click="emit('stop', run.id, cand.id)">{{ $t('arena.action.stop') }}</button>
                  <button
                    v-if="cand.status === 'done'"
                    class="ghost small vote"
                    :class="{ on: cand.vote }"
                    :aria-pressed="cand.vote ? 'true' : 'false'"
                    :title="$t('arena.answer.vote')"
                    data-testid="arena-answer-vote"
                    @click="emit('vote', run.id, cand.id, !cand.vote)"
                  >👍</button>
                  <button v-if="cand.status === 'done'" class="ghost small" data-testid="arena-answer-adopt" @click="adopt(cand)">
                    {{ copied === cand.id ? $t('arena.answer.copied') : $t('arena.answer.adopt') }}
                  </button>
                </span>
              </footer>
              <p v-if="error && adoptedFrom === cand.id" class="err card-err" role="alert" data-testid="arena-answer-adopt-error">{{ error }}</p>
            </article>
          </div>

          <section v-else-if="tab === 'compare'" class="pane-body" data-testid="arena-answer-compare">
            <p v-if="!canReview" class="muted">{{ $t('arena.answer.need-two') }}</p>
            <template v-else>
              <div class="pair">
                <select v-model="left" :aria-label="$t('arena.answer.diff-left')">
                  <option v-for="c in done" :key="c.id" :value="c.id">{{ c.id }} · {{ labelOf(c) }}</option>
                </select>
                <span class="muted">→</span>
                <select v-model="right" :aria-label="$t('arena.answer.diff-right')">
                  <option v-for="c in done" :key="c.id" :value="c.id" :disabled="c.id === left">{{ c.id }} · {{ labelOf(c) }}</option>
                </select>
              </div>
              <pre class="diff" data-testid="arena-answer-diff"><span v-for="(line, i) in diff" :key="i" :class="`d-${line.kind}`">{{ line.kind === 'add' ? '+ ' : line.kind === 'del' ? '− ' : '  ' }}{{ line.text }}
</span></pre>
            </template>

            <h3>{{ $t('arena.answer.table') }}</h3>
            <div class="table-wrap">
              <table class="cmp" data-testid="arena-answer-table">
                <thead>
                  <tr>
                    <th></th>
                    <th v-for="c in run.candidates" :key="c.id">{{ c.id }} · {{ labelOf(c) }}</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(row, i) in rows" :key="i" data-testid="arena-answer-table-row">
                    <td><input v-model="row.label" type="text" :placeholder="$t('arena.answer.row-label')" :aria-label="$t('arena.answer.row-label')" @input="rowsDirty = true" /></td>
                    <td v-for="c in run.candidates" :key="c.id">
                      <input v-model="row.cells[c.id]" type="text" :aria-label="`${row.label} ${c.id}`" @input="rowsDirty = true" />
                    </td>
                    <td><button class="ghost small" :aria-label="$t('arena.start.remove')" @click="removeRow(i)">−</button></td>
                  </tr>
                  <tr class="fixed">
                    <th>{{ $t('arena.col.tokens') }}</th>
                    <td v-for="c in run.candidates" :key="c.id">{{ (statOf(c.id)?.tokens ?? c.tokens).toLocaleString() }}</td>
                    <td></td>
                  </tr>
                  <tr class="fixed">
                    <th>{{ $t('arena.answer.time') }}</th>
                    <td v-for="c in run.candidates" :key="c.id">{{ formatElapsed(elapsedOf(c)) }}</td>
                    <td></td>
                  </tr>
                  <tr class="fixed">
                    <th>{{ $t('arena.answer.votes') }}</th>
                    <td v-for="c in run.candidates" :key="c.id">{{ votes[c.id]?.user ? '👍 ' : '' }}{{ $t('arena.answer.judge-votes', { n: votes[c.id]?.judges ?? 0 }) }}</td>
                    <td></td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="row-acts">
              <button class="ghost small" data-testid="arena-answer-table-add" @click="addRow">＋ {{ $t('arena.answer.row-add') }}</button>
              <button class="ghost small" :disabled="!rowsDirty" data-testid="arena-answer-table-save" @click="saveRows">{{ $t('arena.answer.row-save') }}</button>
            </div>

            <h3>{{ $t('arena.answer.judge-title') }}</h3>
            <p class="muted">{{ $t('arena.answer.judge-hint') }}</p>
            <div class="ask">
              <ArenaAnswererPicker v-model="judgePick" :agent-specs="agentSpecs ?? []" :open-panes="openPanes ?? []" id-prefix="arena-judge" />
              <span v-if="judgeEst" class="muted" data-testid="arena-judge-estimate">{{ $t('arena.answer.extra-estimate', { what: estText(judgeEst) }) }}</span>
              <button class="ghost" :disabled="!canReview" data-testid="arena-answer-judge" @click="askJudge">{{ $t('arena.answer.judge-go') }}</button>
            </div>
            <ul class="extras">
              <li v-for="j in run.judges ?? []" :key="j.id" data-testid="arena-answer-judge-row">
                <strong>{{ j.id }}</strong> · {{ labelOf(j) }} · {{ $t(extraStatusKey(j)) }}
                <template v-if="j.status === 'done'">
                  · <span class="pick">{{ j.vote ? $t('arena.answer.judge-picked', { who: voteLabel(j) }) : $t('arena.answer.judge-no-pick') }}</span>
                  <span v-if="j.vote_invalid" class="err" data-testid="arena-judge-vote-invalid"> · {{ $t('arena.answer.vote-invalid') }}</span>
                  <p class="reason">{{ j.reason }}</p>
                </template>
                <p v-else-if="j.status === 'failed'" class="err">{{ j.error }}</p>
                <button v-if="j.status === 'queued' || j.status === 'answering'" class="ghost small" @click="emit('stop', run.id, j.id)">{{ $t('arena.action.stop') }}</button>
              </li>
            </ul>
          </section>

          <section v-else class="pane-body" data-testid="arena-answer-merge">
            <p class="muted">{{ $t('arena.answer.merge-hint') }}</p>
            <div class="ask">
              <ArenaAnswererPicker v-model="mergePick" :agent-specs="agentSpecs ?? []" :open-panes="openPanes ?? []" id-prefix="arena-merge" />
            </div>
            <textarea v-model="instruction" rows="2" :placeholder="$t('arena.answer.merge-instruction')" :aria-label="$t('arena.answer.merge-instruction')" data-testid="arena-merge-instruction"></textarea>
            <div class="ask">
              <span v-if="mergeEst" class="muted" data-testid="arena-merge-estimate">{{ $t('arena.answer.extra-estimate', { what: estText(mergeEst) }) }}</span>
              <button class="ghost" :disabled="!canReview" data-testid="arena-answer-merge-go" @click="askMerge">{{ $t('arena.answer.merge-go') }}</button>
            </div>
            <p v-if="!canReview" class="muted">{{ $t('arena.answer.need-two') }}</p>
            <div class="cards merges" style="--cols: 1">
              <article v-for="m in [...(run.merges ?? [])].reverse()" :key="m.id" class="card" :class="`st-${m.status}`" data-testid="arena-answer-merge-card">
                <header class="ch">
                  <span class="cid">{{ m.id }}</span>
                  <span class="who" v-truncate>{{ labelOf(m) }}</span>
                  <span class="st">{{ $t(extraStatusKey(m)) }}</span>
                </header>
                <div class="body">
                  <p v-if="m.instruction" class="muted">{{ $t('arena.answer.merge-with', { text: m.instruction }) }}</p>
                  <pre v-if="m.status === 'done'" class="text">{{ m.answer }}</pre>
                  <p v-else-if="m.status === 'failed'" class="err">{{ m.error }}</p>
                  <p v-else class="muted">{{ $t('arena.answer.waiting') }}</p>
                </div>
                <footer class="cf">
                  <span class="acts">
                    <button v-if="m.pane_id && paneAlive(m.pane_id)" class="ghost small" @click="emit('focus-pane', m.pane_id)">{{ $t('arena.answer.show-pane') }}</button>
                    <button v-if="m.status === 'queued' || m.status === 'answering'" class="ghost small" @click="emit('stop', run.id, m.id)">{{ $t('arena.action.stop') }}</button>
                    <button v-if="m.status === 'done'" class="ghost small" @click="adopt(m)">{{ copied === m.id ? $t('arena.answer.copied') : $t('arena.answer.adopt') }}</button>
                  </span>
                </footer>
              </article>
            </div>
          </section>
        </template>
        <p v-else class="muted">{{ $t('arena.answer.empty') }}</p>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.answer-board {
  position: fixed;
  inset: 0;
  z-index: calc(var(--z-modal) + 110);
  display: grid;
  place-items: center;
  padding: 24px;
  background: var(--modal-backdrop);
  backdrop-filter: blur(var(--modal-backdrop-blur));
  -webkit-backdrop-filter: blur(var(--modal-backdrop-blur));
}
.ab-card {
  width: min(1200px, 96vw);
  max-height: 92vh;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px 18px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-lg);
  background: var(--bg-base);
  box-shadow: var(--shadow-modal);
  color: var(--text-primary);
  overflow: hidden;
}
.hdr { display: flex; align-items: center; gap: 10px; }
.hdr h2 { margin: 0; font-size: 16px; flex: 1; }
.x { border: 0; background: none; color: var(--text-secondary); cursor: pointer; font-size: 14px; }
select, button {
  min-height: 28px;
  padding: 0 10px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-primary);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
button.small { min-height: 24px; padding: 0 8px; }
.bar { padding: 8px 10px; border: 1px solid var(--border-default); border-radius: var(--radius-sm); background: var(--bg-subtle); }
.q { font-size: 13px; white-space: pre-wrap; max-height: 5.5em; overflow: auto; }
.meta { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin-top: 6px; font-size: 12px; color: var(--text-secondary); }
.state { font-weight: 600; }
.adopt { display: flex; flex-direction: column; gap: 6px; padding: 10px; border: 1px solid var(--border-default); border-radius: var(--radius-sm); background: var(--bg-subtle); }
.adopt h3 { margin: 0; font-size: 13px; }
.adopt .preview { margin: 0; max-height: 22vh; overflow: auto; white-space: pre-wrap; word-break: break-word; font: inherit; font-size: 12px; padding: 6px; border: 1px solid var(--border-default); border-radius: var(--radius-sm); background: var(--bg-base); }
.dests { display: flex; flex-wrap: wrap; gap: 12px; font-size: 12px; }
.rel { display: flex; align-items: center; gap: 6px; font-size: 12px; min-width: 0; }
.rel-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
button.primary { background: var(--accent-emphasis, var(--accent-focus)); border-color: transparent; color: var(--text-on-emphasis); }
.tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--border-default); }
.tabs button { border: 0; border-bottom: 2px solid transparent; border-radius: 0; background: transparent; }
.tabs button.on { border-bottom-color: var(--accent-fg, currentColor); font-weight: 600; }
.pane-body { display: flex; flex-direction: column; gap: 8px; min-height: 0; overflow: auto; }
.pane-body h3 { margin: 8px 0 0; font-size: 13px; }
.pair, .ask, .row-acts { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.diff { margin: 0; max-height: 40vh; overflow: auto; padding: 8px; border: 1px solid var(--border-default); border-radius: var(--radius-sm); font-size: 12px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
.d-add { display: block; background: var(--diff-add-bg, rgba(46, 160, 67, 0.15)); }
.d-del { display: block; background: var(--diff-del-bg, rgba(248, 81, 73, 0.15)); }
.d-same { display: block; color: var(--text-secondary); }
.table-wrap { overflow: auto; }
.cmp { border-collapse: collapse; font-size: 12px; min-width: 100%; }
.cmp th, .cmp td { border: 1px solid var(--border-default); padding: 4px 6px; text-align: left; vertical-align: top; }
.cmp input { width: 100%; min-width: 80px; border: 0; background: transparent; color: inherit; font: inherit; }
.cmp tr.fixed { color: var(--text-secondary); }
textarea { width: 100%; box-sizing: border-box; padding: 6px 8px; border: 1px solid var(--border-default); border-radius: var(--radius-sm); background: var(--bg-subtle); color: var(--text-primary); font: inherit; font-size: 12px; resize: vertical; }
.extras { margin: 0; padding-left: 18px; font-size: 12px; }
.extras .reason { margin: 4px 0 8px; white-space: pre-wrap; color: var(--text-secondary); }
.vote.on { background: var(--accent-subtle, var(--bg-subtle)); border-color: var(--accent-muted, var(--border-default)); }
.tag.judged { background: var(--accent-subtle, var(--bg-subtle)); color: var(--accent-fg, var(--text-secondary)); }
button:disabled { opacity: 0.5; cursor: default; }
.cards {
  display: grid;
  grid-template-columns: repeat(var(--cols, 3), minmax(0, 1fr));
  gap: 10px;
  min-height: 0;
  overflow: auto;
}
.card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 220px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-md, 8px);
  background: var(--bg-base);
}
.card.st-failed { border-color: var(--danger-fg, #cf222e); }
.card.st-done { border-color: var(--border-strong, var(--border-default)); }
.ch { display: flex; align-items: center; gap: 6px; padding: 8px 10px; border-bottom: 1px solid var(--border-default); font-size: 12px; min-width: 0; }
.cid { font-weight: 700; color: var(--text-secondary); }
.who { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
.tag { padding: 0 6px; border-radius: 999px; background: var(--bg-subtle); color: var(--text-secondary); font-size: 11px; }
.st { color: var(--text-secondary); }
.st-failed .st { color: var(--danger-fg, #cf222e); }
.body { flex: 1; min-height: 0; overflow: auto; padding: 8px 10px; }
.text { margin: 0; white-space: pre-wrap; word-break: break-word; font: inherit; font-size: 12.5px; line-height: 1.5; }
.err { margin: 0; color: var(--danger-fg, #cf222e); font-size: 12px; }
.card-err { padding: 0 10px 8px; white-space: pre-wrap; word-break: break-word; }
.muted { color: var(--text-secondary); font-size: 12px; margin: 0; }
.cf { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 6px 10px; border-top: 1px solid var(--border-default); flex-wrap: wrap; }
.acts { display: inline-flex; gap: 4px; }
@media (max-width: 720px) {
  .cards { grid-template-columns: minmax(0, 1fr); }
}
</style>
