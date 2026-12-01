<script setup lang="ts">
// Model arena, answer mode ("Ask several", plan c2c210): the side-by-side
// board. One card per answerer, filled as each pane's turn ends (App.vue
// listens for arena.answer_update and polls arena.status for tokens and
// time); this component only draws the run and asks.
import { computed, ref } from 'vue'
import { useDialogFocus } from '../composables/useDialogFocus'
import {
  answerPreview,
  answerProgress,
  formatElapsed,
  type ArenaAnswerCandidate,
  type ArenaAnswerRun,
  type ArenaAnswerStatusReply,
} from '../lib/arena'

const props = defineProps<{
  open: boolean
  runs: readonly ArenaAnswerRun[]
  runId: string
  status: ArenaAnswerStatusReply | null
  /** A pane with this id is open in the window. */
  paneAlive: (paneId: string) => boolean
}>()
const emit = defineEmits<{
  close: []
  'select-run': [runId: string]
  'focus-pane': [paneId: string]
  stop: [runId: string, candidate: string]
  'stop-all': [runId: string]
  /** "Use this one": P1 copies it; the full set of destinations comes later. */
  adopt: [runId: string, candidate: string, text: string]
}>()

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

async function adopt(cand: ArenaAnswerCandidate): Promise<void> {
  if (!run.value || !cand.answer) return
  emit('adopt', run.value.id, cand.id, cand.answer)
  copied.value = cand.id
  window.setTimeout(() => { if (copied.value === cand.id) copied.value = '' }, 2000)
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
          <button class="x" :aria-label="$t('action.close')" @click="emit('close')">✕</button>
        </header>

        <template v-if="run">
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

          <div class="cards" :style="{ '--cols': Math.min(run.candidates.length, 4) }">
            <article v-for="cand in run.candidates" :key="cand.id" class="card" :class="`st-${cand.status}`" data-testid="arena-answer-card">
              <header class="ch">
                <span class="cid">{{ cand.id }}</span>
                <span class="who" v-truncate>{{ cand.model || $t('arena.col.default-model', { cli: cand.agent }) }}</span>
                <span v-if="!cand.owned" class="tag">{{ $t('arena.answer.borrowed') }}</span>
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
                  <button v-if="cand.status === 'done'" class="ghost small" data-testid="arena-answer-adopt" @click="adopt(cand)">
                    {{ copied === cand.id ? $t('arena.answer.copied') : $t('arena.answer.adopt') }}
                  </button>
                </span>
              </footer>
            </article>
          </div>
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
.muted { color: var(--text-secondary); font-size: 12px; margin: 0; }
.cf { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 6px 10px; border-top: 1px solid var(--border-default); flex-wrap: wrap; }
.acts { display: inline-flex; gap: 4px; }
@media (max-width: 720px) {
  .cards { grid-template-columns: minmax(0, 1fr); }
}
</style>
