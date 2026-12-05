<script setup lang="ts">
// Model arena: the "start a comparison" dialog. Collects the task, the lineup
// and the limits; App.vue does the starting (arena.start, then one pane per
// candidate) and hands back `busy` / `error`. Two modes: code (experimental,
// one worktree per model) and answer ("Ask several", one question to several
// panes, no git; an answerer may be a pane that is already open). How many
// rows a lineup may have is the Settings maximum (useArenaPrefs).
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import type { AgentSpec } from '@navide/plugin-shell'
import { supportsModel } from '@navide/plugin-shell'
import { useDialogFocus } from '../composables/useDialogFocus'
import { useArenaPrefs } from '../composables/useArenaPrefs'
import {
  ARENA_DEFAULT_BUDGET_USD,
  ARENA_DEFAULT_TIME_LIMIT_MIN,
  ARENA_MIN_CANDIDATES,
  ARENA_MODEL_SUGGESTIONS,
  ARENA_ANSWER_DEFAULT_TIME_LIMIT_MIN,
  accountName,
  arenaCanAdd,
  arenaCandidateId,
  defaultArenaLineup,
  sharedAccountRows,
  type ArenaAnswerInput,
  type ArenaEstimate,
  type ArenaCandidateInput,
  type ArenaMode,
} from '../lib/arena'

export interface ArenaStartRequest {
  mode: ArenaMode
  workspace: string
  task: string
  base: string
  checkCommand: string
  timeLimitMin: number
  budgetUsd: number
  candidates: ArenaCandidateInput[]
  /** Answer mode: each row is a new pane (agent + model) or an open one (paneId). */
  answerers: ArenaAnswerInput[]
  /** Answer mode: the pane the question was asked from ('' = none). */
  sourcePaneId: string
}

export interface ArenaPrefill {
  mode?: ArenaMode
  task?: string
  agent?: string
  model?: string
  sourcePaneId?: string
}

/** An open CLI pane the answer mode can borrow as an answerer. */
export interface ArenaOpenPane {
  id: string
  name: string
  agentKey: string
  model: string
}

const props = defineProps<{
  open: boolean
  workspace: string
  agentSpecs: readonly AgentSpec[]
  prefill?: ArenaPrefill | null
  busy?: boolean
  error?: string
  /** Which modes are switched on (code: Experimental → Model arena; answer: Ask several). */
  codeEnabled?: boolean
  answerEnabled?: boolean
  openPanes?: readonly ArenaOpenPane[]
  /** arena.estimate for the answer lineup; null when the backend could not say. */
  estimate?: (payload: Record<string, unknown>) => Promise<ArenaEstimate | null>
}>()
const emit = defineEmits<{ start: [req: ArenaStartRequest]; cancel: [] }>()

const t = (key: string, params?: Record<string, unknown>): string => i18n.global.t(key, params ?? {})
const specs = computed(() => props.agentSpecs.filter((s) => s.agentKey !== 'terminal' && supportsModel(s)))

const task = ref('')
const base = ref('')
const checkCommand = ref('')
const timeLimitMin = ref(ARENA_DEFAULT_TIME_LIMIT_MIN)
const budgetUsd = ref(ARENA_DEFAULT_BUDGET_USD)
const lineup = ref<ArenaCandidateInput[]>([])
/** Answer mode rows: paneId '' = open a new pane for agent + model. */
const answerers = ref<ArenaAnswerInput[]>([])
const mode = ref<ArenaMode>('answer')
const canPickMode = computed(() => !!props.codeEnabled && props.answerEnabled !== false)
const panes = computed(() => (props.openPanes ?? []).filter((p) => p.agentKey !== 'terminal'))

function reset(): void {
  task.value = props.prefill?.task ?? ''
  base.value = ''
  checkCommand.value = ''
  mode.value = props.answerEnabled === false ? 'code' : (props.prefill?.mode ?? (props.codeEnabled ? 'code' : 'answer'))
  if (!props.codeEnabled) mode.value = 'answer'
  timeLimitMin.value = mode.value === 'answer' ? ARENA_ANSWER_DEFAULT_TIME_LIMIT_MIN : ARENA_DEFAULT_TIME_LIMIT_MIN
  budgetUsd.value = ARENA_DEFAULT_BUDGET_USD
  const rows = defaultArenaLineup(specs.value.map((s) => s.agentKey))
  const seed = props.prefill?.agent
  if (seed && rows.length) rows[0] = { agent: seed, model: props.prefill?.model ?? '' }
  lineup.value = rows
  answerers.value = rows.map((r) => ({ ...r, paneId: '', account: '' }))
}

watch(mode, (m) => {
  timeLimitMin.value = m === 'answer' ? ARENA_ANSWER_DEFAULT_TIME_LIMIT_MIN : ARENA_DEFAULT_TIME_LIMIT_MIN
})

/** Picking an open pane takes its CLI and model; '' goes back to a new pane. */
function pickPane(row: ArenaAnswerInput, paneId: string): void {
  row.paneId = paneId
  const pane = panes.value.find((p) => p.id === paneId)
  row.account = ''
  if (pane) {
    row.agent = pane.agentKey
    row.model = pane.model
  }
}
// ── Estimate (answer mode, P2): advice only — nothing here stops a send ──
const est = ref<ArenaEstimate | null>(null)
let estTimer = 0
let estSeq = 0
async function runEstimate(): Promise<void> {
  const seq = ++estSeq
  const reply = await props.estimate?.({
    task: task.value,
    budget_usd: Number(budgetUsd.value) || 0,
    candidates: answerers.value.map((r) => ({ agent: r.agent, model: r.model, account: r.account || '' })),
  }) ?? null
  if (seq === estSeq) est.value = reply
}
watch([mode, task, answerers, budgetUsd, () => props.open], () => {
  window.clearTimeout(estTimer)
  if (mode.value !== 'answer' || !props.estimate || !props.open) {
    est.value = null
    return
  }
  estTimer = window.setTimeout(() => { void runEstimate() }, 400)
}, { deep: true, immediate: true })
onBeforeUnmount(() => window.clearTimeout(estTimer))

const estRow = (i: number) => est.value?.candidates[i] ?? null
const shared = computed(() => new Set(est.value ? sharedAccountRows(est.value.candidates) : []))
function quotaText(i: number): string {
  const q = estRow(i)?.quota
  if (!q || q.used_pct === null) return t('arena.answer.quota-unknown')
  return t(q.exhausted ? 'arena.answer.quota-exhausted' : 'arena.answer.quota-used', { pct: Math.round(q.used_pct) })
}
function suggestName(i: number): string {
  const row = estRow(i)
  return row?.suggest_account ? accountName(row, row.suggest_account, t('arena.answer.account-default')) : ''
}
function takeSuggestion(i: number): void {
  const row = estRow(i)
  if (row?.suggest_account) answerers.value[i].account = row.suggest_account
}
const fmtUsd = (n: number | null | undefined): string => (n == null ? '—' : `US$ ${n.toFixed(n < 0.1 ? 3 : 2)}`)

const takenPanes = computed(() => new Set(answerers.value.map((r) => r.paneId).filter(Boolean)))
const newPaneCount = computed(() => answerers.value.filter((r) => !r.paneId).length)

watch(() => props.open, (open) => { if (open) reset() }, { immediate: true })

const root = ref<HTMLElement | null>(null)
const taskBox = ref<HTMLTextAreaElement | null>(null)
useDialogFocus(root, () => taskBox.value)

const { arenaMaxCandidates } = useArenaPrefs()
const canAdd = computed(() => arenaCanAdd(rowCount.value, arenaMaxCandidates.value))
/** The lineup label: "2–8" under a maximum, "at least 2" without one. */
const lineupLabel = (key: 'arena.answer.answerers' | 'arena.start.models'): string => arenaMaxCandidates.value
  ? t(key, { min: ARENA_MIN_CANDIDATES, max: arenaMaxCandidates.value })
  : t(`${key}-min`, { min: ARENA_MIN_CANDIDATES })

function addRow(): void {
  const rows = mode.value === 'answer' ? answerers.value : lineup.value
  if (!canAdd.value) return
  const first = specs.value[0]?.agentKey ?? 'claude'
  if (mode.value === 'answer') answerers.value.push({ agent: first, model: '', paneId: '', account: '' })
  else lineup.value.push({ agent: first, model: '' })
}
function removeRow(i: number): void {
  const rows = mode.value === 'answer' ? answerers.value : lineup.value
  if (rows.length <= ARENA_MIN_CANDIDATES) return
  rows.splice(i, 1)
}
const rowCount = computed(() => (mode.value === 'answer' ? answerers.value.length : lineup.value.length))

const labelOf = (key: string): string => specs.value.find((s) => s.agentKey === key)?.label ?? key
const suggestions = (agent: string): readonly string[] => ARENA_MODEL_SUGGESTIONS[agent] ?? []

const canStart = computed(() => {
  if (props.busy || !props.workspace || task.value.trim().length === 0) return false
  const rows = mode.value === 'answer' ? answerers.value : lineup.value
  return rows.length >= ARENA_MIN_CANDIDATES && rows.every((r) => !!r.agent)
})

function submit(): void {
  if (!canStart.value) return
  emit('start', {
    mode: mode.value,
    answerers: mode.value === 'answer'
      ? answerers.value.map((r, i) => {
        const e = estRow(i)
        return {
          agent: r.agent,
          model: r.paneId ? r.model : r.model.trim(),
          paneId: r.paneId || '',
          account: r.paneId ? '' : (r.account || ''),
          estTokens: e ? e.input_tokens + e.output_tokens : 0,
        }
      })
      : [],
    sourcePaneId: props.prefill?.sourcePaneId ?? '',
    workspace: props.workspace,
    task: task.value.trim(),
    base: base.value.trim(),
    checkCommand: checkCommand.value.trim(),
    timeLimitMin: Number(timeLimitMin.value) || 0,
    budgetUsd: Number(budgetUsd.value) || 0,
    candidates: lineup.value.map((r) => ({ agent: r.agent, model: r.model.trim() })),
  })
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="arena-start nv-modal-overlay" @click.self="emit('cancel')" @keydown.esc="emit('cancel')">
      <section
        ref="root"
        class="arena-start-card nv-modal-shell"
        role="dialog"
        aria-modal="true"
        :aria-label="$t('arena.start.title')"
        data-testid="arena-start-dialog"
      >
        <header class="hdr">
          <h2 v-if="mode === 'answer'">{{ $t('arena.answer.title') }}</h2>
          <h2 v-else>{{ $t('arena.start.title') }} <span class="exp">{{ $t('arena.experimental') }}</span></h2>
          <button class="x" :aria-label="$t('action.close')" @click="emit('cancel')">✕</button>
        </header>
        <div v-if="canPickMode" class="modes" role="radiogroup" :aria-label="$t('arena.answer.mode')" data-testid="arena-mode">
          <button role="radio" :aria-checked="mode === 'answer'" :class="{ on: mode === 'answer' }" data-testid="arena-mode-answer" @click="mode = 'answer'">{{ $t('arena.answer.mode-answer') }}</button>
          <button role="radio" :aria-checked="mode === 'code'" :class="{ on: mode === 'code' }" data-testid="arena-mode-code" @click="mode = 'code'">{{ $t('arena.answer.mode-code') }} <span class="exp">{{ $t('arena.experimental') }}</span></button>
        </div>
        <p class="sub">{{ mode === 'answer' ? $t('arena.answer.subtitle') : $t('arena.start.subtitle') }}</p>

        <label class="field">
          <span class="lb">{{ mode === 'answer' ? $t('arena.answer.question') : $t('arena.start.task') }}</span>
          <textarea ref="taskBox" v-model="task" rows="4" :placeholder="mode === 'answer' ? $t('arena.answer.question-placeholder') : $t('arena.start.task-placeholder')" data-testid="arena-task"></textarea>
        </label>

        <div v-if="mode === 'answer'" class="field">
          <span class="lb">{{ lineupLabel('arena.answer.answerers') }}</span>
          <div v-for="(row, i) in answerers" :key="i" class="cand ans" data-testid="arena-answerer-row">
            <span class="cid">{{ arenaCandidateId(i) }}</span>
            <select :value="row.paneId" :aria-label="$t('arena.answer.pane')" data-testid="arena-answerer-pane" @change="pickPane(row, ($event.target as HTMLSelectElement).value)">
              <option value="">{{ $t('arena.answer.new-pane') }}</option>
              <option v-for="p in panes" :key="p.id" :value="p.id" :disabled="p.id !== row.paneId && takenPanes.has(p.id)">{{ p.name }}</option>
            </select>
            <template v-if="!row.paneId">
              <select v-model="row.agent" :aria-label="$t('arena.start.cli')">
                <option v-for="s in specs" :key="s.agentKey" :value="s.agentKey">{{ s.label }}</option>
              </select>
              <input
                v-model="row.model"
                type="text"
                spellcheck="false"
                :list="`arena-models-a${i}`"
                :placeholder="$t('arena.start.model-default', { cli: labelOf(row.agent) })"
                :aria-label="$t('spawn.model.label')"
              />
              <datalist :id="`arena-models-a${i}`">
                <option v-for="m in suggestions(row.agent)" :key="m" :value="m" />
              </datalist>
            </template>
            <span v-else class="borrowed" v-truncate>{{ labelOf(row.agent) }}{{ row.model ? ` · ${row.model}` : '' }} · {{ $t('arena.answer.borrowed') }}</span>
            <button class="ghost" :disabled="answerers.length <= ARENA_MIN_CANDIDATES" :aria-label="$t('arena.start.remove')" @click="removeRow(i)">−</button>
            <div v-if="estRow(i)" class="quota" :class="`lv-${estRow(i)!.quota.level}`" data-testid="arena-answerer-quota">
              <select
                v-if="!row.paneId && estRow(i)!.accounts.length > 1"
                v-model="row.account"
                :aria-label="$t('arena.answer.account')"
                data-testid="arena-answerer-account"
              >
                <option value="">{{ $t('arena.answer.account-current') }}</option>
                <option v-for="a in estRow(i)!.accounts" :key="a.slot_id" :value="a.slot_id">{{ a.name || $t('arena.answer.account-default') }}</option>
              </select>
              <span class="meter"><i :style="{ width: `${estRow(i)!.quota.used_pct ?? 0}%` }"></i></span>
              <span class="qt">{{ quotaText(i) }}</span>
              <button
                v-if="!row.paneId && estRow(i)!.suggest_account"
                class="ghost small"
                data-testid="arena-answerer-suggest"
                @click="takeSuggestion(i)"
              >{{ $t('arena.answer.suggest-account', { name: suggestName(i) }) }}</button>
              <span v-if="shared.has(i)" class="qt shared">{{ $t('arena.answer.shared-account') }}</span>
              <span class="cost">{{ $t('arena.answer.row-estimate', { tokens: (estRow(i)!.input_tokens + estRow(i)!.output_tokens).toLocaleString(), usd: fmtUsd(estRow(i)!.usd) }) }}</span>
            </div>
          </div>
          <button v-if="canAdd" class="ghost add" @click="addRow">＋ {{ $t('arena.answer.add') }}</button>
        </div>

        <div v-if="mode === 'code'" class="two">
          <label class="field">
            <span class="lb">{{ $t('arena.start.base') }}</span>
            <input v-model="base" type="text" spellcheck="false" placeholder="HEAD" />
          </label>
          <label class="field">
            <span class="lb">{{ $t('arena.start.check') }}</span>
            <input v-model="checkCommand" type="text" spellcheck="false" :placeholder="$t('arena.start.check-placeholder')" />
          </label>
        </div>

        <div v-if="mode === 'code'" class="field">
          <span class="lb">{{ lineupLabel('arena.start.models') }}</span>
          <div v-for="(row, i) in lineup" :key="i" class="cand" data-testid="arena-candidate-row">
            <span class="cid">{{ arenaCandidateId(i) }}</span>
            <select v-model="row.agent" :aria-label="$t('arena.start.cli')">
              <option v-for="s in specs" :key="s.agentKey" :value="s.agentKey">{{ s.label }}</option>
            </select>
            <input
              v-model="row.model"
              type="text"
              spellcheck="false"
              :list="`arena-models-${i}`"
              :placeholder="$t('arena.start.model-default', { cli: labelOf(row.agent) })"
              :aria-label="$t('spawn.model.label')"
            />
            <datalist :id="`arena-models-${i}`">
              <option v-for="m in suggestions(row.agent)" :key="m" :value="m" />
            </datalist>
            <button class="ghost" :disabled="lineup.length <= ARENA_MIN_CANDIDATES" :aria-label="$t('arena.start.remove')" @click="removeRow(i)">−</button>
          </div>
          <button v-if="canAdd" class="ghost add" @click="addRow">＋ {{ $t('arena.start.add') }}</button>
        </div>

        <div class="two">
          <label class="field">
            <span class="lb">{{ $t('arena.start.time-limit') }}</span>
            <input v-model.number="timeLimitMin" type="number" min="0" step="5" />
          </label>
          <label class="field">
            <span class="lb">{{ mode === 'answer' ? $t('arena.answer.budget') : $t('arena.start.budget') }}</span>
            <input v-model.number="budgetUsd" type="number" min="0" step="0.5" />
          </label>
        </div>

        <div v-if="mode === 'answer'" class="estimate" data-testid="arena-estimate">
          <div>{{ $t('arena.answer.estimate', { n: rowCount, fresh: newPaneCount }) }}</div>
          <div v-if="est" data-testid="arena-estimate-total">
            {{ $t('arena.answer.estimate-total', { tokens: est.total_tokens.toLocaleString(), usd: fmtUsd(est.total_usd) }) }}
            <span v-if="est.unpriced" class="muted">{{ $t('arena.answer.estimate-unpriced', { n: est.unpriced }) }}</span>
          </div>
          <div v-if="est?.over_budget" class="warn" role="status" data-testid="arena-estimate-over">{{ $t('arena.answer.over-budget', { usd: fmtUsd(est.budget_usd) }) }}</div>
          <div class="muted">{{ $t('arena.answer.estimate-note') }}</div>
          <div class="muted">{{ $t('arena.answer.estimate-nogit') }}</div>
        </div>
        <div v-else class="estimate" data-testid="arena-estimate">
          <div>{{ $t('arena.start.estimate', { panes: lineup.length }) }}</div>
          <div class="muted">{{ $t('arena.start.estimate-branches') }}</div>
          <div class="muted">{{ $t('arena.start.estimate-budget', { total: (lineup.length * (Number(budgetUsd) || 0)).toFixed(2) }) }}</div>
        </div>

        <p v-if="error" class="err" role="alert">{{ error }}</p>

        <footer class="actions">
          <button class="ghost" @click="emit('cancel')">{{ $t('action.cancel') }}</button>
          <button class="primary" :disabled="!canStart" data-testid="arena-start" @click="submit">
            {{ busy ? $t('arena.start.starting') : mode === 'answer' ? $t('arena.answer.go') : $t('arena.start.go') }}
          </button>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.arena-start {
  position: fixed;
  inset: 0;
  z-index: calc(var(--z-modal) + 120);
  display: grid;
  place-items: center;
  padding: 24px;
  background: var(--modal-backdrop);
  backdrop-filter: blur(var(--modal-backdrop-blur));
  -webkit-backdrop-filter: blur(var(--modal-backdrop-blur));
}
.arena-start-card {
  width: min(640px, 94vw);
  max-height: 90vh;
  overflow: auto;
  padding: 18px 20px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-lg);
  background: var(--bg-base);
  box-shadow: var(--shadow-modal);
  color: var(--text-primary);
}
.hdr { display: flex; align-items: center; justify-content: space-between; }
h2 { margin: 0; font-size: 16px; }
.exp { margin-left: 6px; font-size: 11px; font-weight: 400; color: var(--text-secondary); }
.sub { margin: 4px 0 14px; color: var(--text-secondary); font-size: 12px; }
.x { border: 0; background: none; color: var(--text-secondary); cursor: pointer; font-size: 14px; }
.field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 12px; min-width: 0; }
.lb { font-size: 12px; font-weight: 600; color: var(--text-secondary); }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
textarea, input, select {
  min-width: 0;
  padding: 6px 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-primary);
  font: inherit;
  font-size: 13px;
}
textarea { resize: vertical; }
.cand { display: grid; grid-template-columns: 18px 160px 1fr 28px; gap: 6px; align-items: center; margin-bottom: 6px; }
.cid { font-weight: 700; font-size: 12px; color: var(--text-secondary); text-align: center; }
.cand.ans { grid-template-columns: 18px 130px 180px 1fr 28px; }
.quota { grid-column: 2 / 6; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 11.5px; color: var(--text-secondary); }
.quota select { padding: 2px 6px; font-size: 11.5px; }
.quota .meter { width: 72px; height: 5px; border-radius: 3px; background: var(--border-default); overflow: hidden; }
.quota .meter i { display: block; height: 100%; background: var(--success-fg, #1a7f37); }
.quota.lv-warn .meter i { background: var(--attention-fg, #bf8700); }
.quota.lv-warn .qt { color: var(--attention-fg, #bf8700); }
.quota.lv-danger .meter i { background: var(--danger-fg, #cf222e); }
.quota.lv-danger .qt { color: var(--danger-fg, #cf222e); }
.quota .shared { color: var(--attention-fg, #bf8700); }
.quota .cost { margin-left: auto; }
button.small { min-height: 22px; padding: 0 8px; font-size: 11.5px; }
.warn { color: var(--attention-fg, #bf8700); }
.borrowed { grid-column: 3 / 5; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; color: var(--text-secondary); }
.modes { display: inline-flex; gap: 0; margin: 10px 0 0; border: 1px solid var(--border-default); border-radius: var(--radius-sm); overflow: hidden; }
.modes button { border: 0; border-radius: 0; min-height: 28px; background: transparent; }
.modes button.on { background: var(--bg-subtle); font-weight: 600; }
button {
  min-height: 30px;
  padding: 0 12px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-primary);
  cursor: pointer;
}
button:disabled { opacity: 0.5; cursor: default; }
button.primary { background: var(--accent-emphasis, var(--accent-focus)); border-color: transparent; color: var(--text-on-emphasis); }
.add { align-self: flex-start; }
.estimate {
  padding: 8px 10px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  font-size: 12px;
  margin-bottom: 12px;
}
.muted { color: var(--text-secondary); }
.err { color: var(--danger-fg, #cf222e); font-size: 12px; margin: 0 0 10px; }
.actions { display: flex; justify-content: flex-end; gap: 8px; }
@media (max-width: 560px) {
  .two { grid-template-columns: 1fr; }
  .cand { grid-template-columns: 18px 1fr 28px; }
  .cand input { grid-column: 2 / 4; }
  .cand.ans { grid-template-columns: 18px 1fr 28px; }
  .cand.ans select, .borrowed { grid-column: 2 / 4; }
}
</style>
