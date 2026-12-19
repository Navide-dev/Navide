<script setup lang="ts">
// The status bar's progress island (plan 102303, option B): a light chip left
// of the bell plus a 2px line along the bar's top edge, fed by
// useProgressIsland. Hidden while no job is listed. One job shows its label
// and progress, several their count; a finished one shows its summary briefly,
// a failed one stays until dismissed in the popover, which lists every job.
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { jobFraction, useProgressIsland, type ProgressJobState } from '../composables/useProgressIsland'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ toggle: []; close: [] }>()
const { t, locale } = useI18n()
const { jobs, dismiss } = useProgressIsland()

const running = computed(() => jobs.value.filter((job) => job.status === 'running'))
const failed = computed(() => jobs.value.filter((job) => job.status === 'failed'))
const finished = computed(() => jobs.value.filter((job) => job.status === 'done'))

/** Average progress of the running jobs with a known total; null when none has one. */
const overall = computed<number | null>(() => {
  const known = running.value.map(jobFraction).filter((f): f is number => f !== null)
  return known.length ? known.reduce((a, b) => a + b, 0) / known.length : null
})

function countText(job: Pick<ProgressJobState, 'total' | 'done' | 'percent'>): string {
  if (job.total === undefined) return ''
  if (!job.percent) return `${Math.min(job.done, job.total)}/${job.total}`
  const percent = new Intl.NumberFormat(locale.value, { style: 'percent', maximumFractionDigits: 0 })
  return percent.format(Math.floor((jobFraction(job) ?? 0) * 100) / 100)
}

const chipText = computed(() => {
  if (running.value.length === 1) return running.value[0].label
  if (running.value.length > 1) return t('progressIsland.running', { count: running.value.length })
  if (failed.value.length === 1) return failed.value[0].summary ?? failed.value[0].label
  if (failed.value.length > 1) return t('progressIsland.failedCount', { count: failed.value.length })
  return finished.value.at(-1)?.summary ?? ''
})

const state = computed<'running' | 'failed' | 'done'>(() =>
  running.value.length ? 'running' : failed.value.length ? 'failed' : 'done')

// The action leads somewhere else (a settings page, a pane), so the popover goes.
function runAction(run: () => void): void {
  emit('close')
  run()
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.open) emit('close')
}

// The popover goes with the last job, so it does not reopen with the next one.
watch(() => jobs.value.length, (count) => {
  if (count === 0 && props.open) emit('close')
})
onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <template v-if="jobs.length > 0">
    <span
      v-if="running.length > 0"
      class="nv-sbi-line"
      :class="{ 'nv-sbi-line--unknown': overall === null }"
      :style="overall === null ? undefined : { width: `${Math.round(overall * 100)}%` }"
      aria-hidden="true"
    />
    <span
      class="sb-item sb-clickable nv-sbi"
      :class="`nv-sbi--${state}`"
      role="button"
      tabindex="0"
      :aria-label="chipText"
      :title="running.length === 1 ? running[0].hint : undefined"
      @click="emit('toggle')"
      @keydown.enter="emit('toggle')"
    >
      <template v-if="state === 'running'">
        <span v-if="overall === null" class="nv-sbi-spin" aria-hidden="true" />
        <span v-else class="nv-sbi-bar" aria-hidden="true"><span class="nv-sbi-fill" :style="{ width: `${Math.round(overall * 100)}%` }" /></span>
      </template>
      <span v-else class="nv-sbi-mark" aria-hidden="true">{{ state === 'failed' ? '⚠' : '✓' }}</span>
      <span v-truncate class="nv-sbi-text">{{ chipText }}</span>
      <span v-if="running.length === 1 && countText(running[0])" class="nv-sbi-count">{{ countText(running[0]) }}</span>
      <span v-if="state === 'running' && failed.length > 0" class="nv-sbi-warn">⚠ {{ failed.length }}</span>
      <span v-if="state === 'failed'" class="nv-sbi-view">· {{ t('progressIsland.view') }}</span>
    </span>
    <template v-if="props.open">
      <div class="nv-sbp-backdrop" @click="emit('close')" />
      <div class="nv-sbp-pop nv-popover" role="dialog" :aria-label="t('progressIsland.heading')" @click.stop>
        <div class="nv-sbp-head">
          <span class="nv-sbp-title">{{ t('progressIsland.heading') }}</span>
          <button class="nv-sbp-btn" data-act="close" :title="t('progressIsland.close')" @click="emit('close')">✕</button>
        </div>
        <ul class="nv-sbp-rows">
          <li v-for="job in jobs" :key="job.id" class="nv-sbp-row" :class="`nv-sbp-row--${job.status}`" :data-id="job.id">
            <div class="nv-sbp-line">
              <span v-if="job.status === 'done'" class="nv-sbi-mark nv-sbp-ok" aria-hidden="true">✓</span>
              <span v-else-if="job.status === 'failed'" class="nv-sbi-mark nv-sbp-bad" aria-hidden="true">⚠</span>
              <span class="nv-sbp-label" :title="job.hint">{{ job.status === 'running' ? job.label : job.summary }}</span>
              <span v-if="job.status === 'running'" class="nv-sbi-count">{{ countText(job) }}</span>
              <button
                v-if="job.action"
                class="nv-btn nv-btn--sm"
                data-act="action"
                @click="runAction(job.action.run)"
              >{{ job.action.label }}</button>
              <button
                v-if="job.status === 'failed' || (job.status === 'done' && job.sticky)"
                class="nv-btn nv-btn--sm"
                data-act="dismiss"
                @click="dismiss(job.id)"
              >{{ t('progressIsland.dismiss') }}</button>
            </div>
            <div v-if="job.status === 'running'" class="nv-sbp-track">
              <span v-if="jobFraction(job) === null" class="nv-sbp-unknown" />
              <span v-else class="nv-sbi-fill" :style="{ width: `${Math.round((jobFraction(job) ?? 0) * 100)}%` }" />
            </div>
            <ul v-if="job.status === 'failed' && job.details.length" class="nv-sbp-details">
              <li v-for="(line, index) in job.details" :key="index">{{ line }}</li>
            </ul>
          </li>
        </ul>
      </div>
    </template>
  </template>
</template>

<style scoped>
/* Along the status bar's top edge; .statusbar is the positioned ancestor. */
.nv-sbi-line {
  position: absolute;
  top: -1px;
  left: 0;
  height: 2px;
  background: var(--accent-fg);
  transition: width 0.3s ease;
  pointer-events: none;
}
.nv-sbi-line--unknown {
  width: 30%;
  animation: nv-sbi-slide 1.4s ease-in-out infinite;
}
@keyframes nv-sbi-slide {
  from { left: -30%; }
  to { left: 100%; }
}
/* The status bar's item look (App.vue's .sb-item is scoped to App), as a
   light chip like the bar's groups. */
.nv-sbi {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 0 7px;
  height: 22px;
  border-radius: 4px;
  box-shadow: inset 0 0 0 1px var(--border-muted);
  color: var(--text-secondary);
  cursor: pointer;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  transition: background 0.12s, color 0.12s;
}
.nv-sbi:hover {
  background: var(--bg-hover);
  color: var(--text-bright);
}
.nv-sbi--done { color: var(--success-fg); }
.nv-sbi--failed {
  color: var(--attention-fg);
  box-shadow: inset 0 0 0 1px var(--attention-fg);
}
.nv-sbi-text {
  max-width: 16em;
  overflow: hidden;
  text-overflow: ellipsis;
}
.nv-sbi-count { color: var(--text-muted); }
.nv-sbi-warn,
.nv-sbp-bad { color: var(--attention-fg); }
.nv-sbp-ok { color: var(--success-fg); }
.nv-sbi-view { color: var(--accent-fg); }
.nv-sbi-bar {
  position: relative;
  width: 28px;
  height: 4px;
  border-radius: 2px;
  background: var(--border-muted);
  overflow: hidden;
}
.nv-sbi-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--accent-fg);
  transition: width 0.3s ease;
}
.nv-sbi-spin {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  border: 1.5px solid var(--border-muted);
  border-top-color: var(--accent-fg);
  animation: nv-sbi-spin 0.8s linear infinite;
}
@keyframes nv-sbi-spin {
  to { transform: rotate(360deg); }
}
@media (prefers-reduced-motion: reduce) {
  .nv-sbi-line--unknown,
  .nv-sbi-spin,
  .nv-sbp-unknown { animation-duration: 3s; }
}
.nv-sbp-backdrop {
  position: fixed;
  inset: 0;
  z-index: 999;
}
.nv-sbp-pop {
  position: fixed;
  right: 8px;
  bottom: 30px;
  z-index: 1000;
  width: 320px;
  max-height: 60vh;
  overflow-y: auto;
  border-radius: var(--radius-popover);
  background: var(--bg-subtle);
  border: 1px solid var(--border-muted);
  box-shadow: var(--shadow-popover);
  font-size: var(--font-xs);
  color: var(--text-secondary);
}
.nv-sbp-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border-muted);
}
.nv-sbp-title {
  flex: 1;
  min-width: 0;
  font-weight: 600;
  color: var(--text-bright);
}
.nv-sbp-btn {
  flex: none;
  background: var(--bg-hover);
  color: var(--text-secondary);
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  padding: 2px 7px;
  font-size: var(--font-3xs);
  cursor: pointer;
}
.nv-sbp-rows {
  margin: 0;
  padding: 8px 10px;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.nv-sbp-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.nv-sbp-line {
  display: flex;
  align-items: center;
  gap: 6px;
}
.nv-sbp-label {
  flex: 1;
  min-width: 0;
  color: var(--text-primary);
  overflow-wrap: anywhere;
}
.nv-sbp-track {
  position: relative;
  height: 4px;
  border-radius: 2px;
  background: var(--border-muted);
  overflow: hidden;
}
.nv-sbp-unknown {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 30%;
  background: var(--accent-fg);
  animation: nv-sbi-slide 1.4s ease-in-out infinite;
}
.nv-sbp-details {
  margin: 0;
  padding: 0 0 0 16px;
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}
</style>
