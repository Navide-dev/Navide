<script setup lang="ts">
// WHERE TOKENS GO: this workspace's tokens over the panel's day / week range by
// what the calls were answering (typed, another pane, a schedule, ...). One bar
// for the whole, a row per purpose; a row opens to the panes and CLIs behind it.
// Read-only, from the per-call ledger.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { vTruncate } from '@navide/plugin-ui/foundation'
import type { useBackend } from '../composables/useBackend'
import { agentVendorLabel } from '../lib/agentIdentity'
import { fmtShare, originPurposes, type OriginReport } from '../lib/tokenOrigins'
import { fmtTokens, rangeDays, utcOffsetMin, type TokenRange } from '../lib/tokenViews'

const props = defineProps<{
  backend: ReturnType<typeof useBackend>
  workspacePath: string
  range: TokenRange
}>()

/** Panes listed under an open purpose; the rest are counted. */
const PANES_SHOWN = 8

const report = ref<OriginReport | null>(null)
const error = ref('')
const open = ref<string | null>(null)
let sequence = 0

async function load(): Promise<void> {
  if (props.backend.status.value !== 'connected' || !props.workspacePath) return
  const current = ++sequence
  const span = rangeDays(props.range)
  const resp = await props.backend.send<OriginReport>('tokens.origin_report', {
    cwd: props.workspacePath, since: span[0], until: span[span.length - 1], utc_offset_min: utcOffsetMin(),
  })
  if (current !== sequence) return
  if (!resp.ok || !resp.payload?.ok) {
    error.value = resp.payload?.error || resp.error?.message || 'failed'
    return
  }
  error.value = ''
  report.value = resp.payload
}

watch(
  () => [props.backend.status.value, props.workspacePath, props.range] as const,
  () => void load(),
  { immediate: true },
)
// The ledger grows with every call; follow it at most every 15 seconds.
let lastChange = 0
function onTokensChanged(): void {
  const now = Date.now()
  if (now - lastChange < 15_000) return
  lastChange = now
  void load()
}
// `tokens.notice` replaces `tokens.changed` on a backend that knows tokens.watch.
const unsub = props.backend.on('tokens.changed', onTokensChanged)
const unsubNotice = props.backend.on('tokens.notice', onTokensChanged)
let releaseWatch: (() => void) | undefined
watch(() => props.workspacePath, (path) => {
  releaseWatch?.()
  releaseWatch = path ? props.backend.watchTokens?.(path) : undefined
}, { immediate: true })
onBeforeUnmount(() => {
  unsub()
  unsubNotice()
  releaseWatch?.()
})

const purposes = computed(() => originPurposes(report.value?.rows ?? [], report.value?.pane_names ?? {}))
const total = computed(() => purposes.value.reduce((sum, p) => sum + p.tokens, 0))
</script>

<template>
  <div class="by-origin" data-view="by-origin">
    <div v-if="error" class="muted">{{ error }}</div>
    <div v-else-if="!purposes.length" class="muted" data-part="empty">{{ $t('token-views.no-ledger-data') }}</div>
    <div v-else class="card">
      <div class="top">
        <span class="total" data-part="total">{{ fmtTokens(total) }}</span>
        <span class="caption" v-truncate>{{ $t(range === 'day' ? 'token-views.day-tokens' : 'token-views.week-tokens') }}</span>
        <span class="share" v-truncate>{{ $t('token-origins.share') }}</span>
      </div>
      <div class="bar" data-part="bar">
        <span v-for="p in purposes" :key="p.id" class="seg" :style="{ flexGrow: p.tokens, background: p.color }" />
      </div>
      <template v-for="p in purposes" :key="p.id">
        <button
          type="button"
          class="row"
          :class="{ open: open === p.id }"
          :data-origin="p.id"
          :aria-expanded="open === p.id"
          @click="open = open === p.id ? null : p.id"
        >
          <span class="swatch" :style="{ background: p.color }" />
          <span class="name" v-truncate>{{ $t(`token-origins.${p.id}`) }}</span>
          <span class="pct">{{ fmtShare(p.pct) }}</span>
          <span class="caret">{{ open === p.id ? '▾' : '▸' }}</span>
        </button>
        <div v-if="open === p.id" class="detail" data-part="detail">
          <div class="muted">
            {{ fmtTokens(p.tokens) }}<template v-if="p.calls"> · {{ $t('token-origins.calls', { n: p.calls.toLocaleString('en-US') }) }}</template>
          </div>
          <div v-for="pane in p.panes.slice(0, PANES_SHOWN)" :key="`${pane.vendor}:${pane.name}`" class="pane-row" data-row="pane">
            <span class="who" v-truncate>{{ pane.name || $t('token-origins.unnamed-pane') }} <span class="cli">{{ agentVendorLabel(pane.vendor) }}</span></span>
            <span class="track"><span class="fill" :style="{ width: `${pane.pct}%`, background: p.color }" /></span>
            <span class="pct">{{ fmtShare(pane.pct) }}</span>
          </div>
          <div v-if="p.panes.length > PANES_SHOWN" class="muted" data-part="more">
            {{ $t('token-origins.more-panes', { n: p.panes.length - PANES_SHOWN }) }}
          </div>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.by-origin { font-size: var(--font-2xs); }
.muted { color: var(--text-secondary); padding: 2px 0; }
.card { border: 1px solid var(--border-default); border-radius: var(--radius-sm); padding: 8px 10px; }
.top { display: flex; align-items: baseline; gap: 6px; margin-bottom: 6px; }
.total { font-size: var(--font-lg); font-weight: 600; color: var(--text-bright); }
.caption, .share { color: var(--text-secondary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.caption { flex: 1; }
.bar { display: flex; gap: 1px; height: 10px; border-radius: 3px; overflow: hidden; margin-bottom: 6px; }
.seg { flex-basis: 0; min-width: 2px; }
.row {
  appearance: none; background: transparent; border: 0; font: inherit; color: var(--text-primary);
  display: flex; align-items: center; gap: 6px; width: 100%; padding: 4px 6px; border-radius: 4px; cursor: pointer; text-align: left;
}
.row:hover, .row.open { background: var(--bg-subtle); }
.swatch { width: 8px; height: 8px; border-radius: 2px; flex: none; }
.name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pct { font-weight: 600; font-variant-numeric: tabular-nums; color: var(--text-bright); text-align: right; }
.caret { color: var(--text-secondary); width: 1ch; }
.detail { padding: 2px 6px 6px 20px; }
.pane-row { display: grid; grid-template-columns: minmax(0, 1fr) 30% 6ch; align-items: center; gap: 6px; padding: 2px 0; }
.who { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cli { color: var(--text-secondary); font-size: var(--font-3xs); }
.track { height: 6px; border-radius: 3px; background: var(--bg-subtle); overflow: hidden; }
.fill { display: block; height: 100%; }
</style>
