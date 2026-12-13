<script setup lang="ts">
// The last item of the Formatted transcript while the CLI works and no live
// step shows it: the latest lines of what it wrote (its own input area,
// spinner, tips and key hints left out), with how long it has been at it. Read from the terminal's buffer once per frame while mounted; it is
// mounted only while it shows.
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { progressLines } from '../lib/richLiveScreen'
import RichLinkText from './RichLinkText.vue'

const LINES = 6

const bridge = inject(paneInputKey, null)
const lines = ref<string[]>([])
const startedAt = Date.now()
const now = ref(startedAt)

const elapsed = computed(() => {
  const s = Math.max(0, Math.floor((now.value - startedAt) / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
})

function read(): void {
  if (!bridge) return
  const screen = bridge.readVisibleLines?.().join('\n') ?? bridge.readVisibleScreen()
  lines.value = progressLines(screen, LINES)
}

let frame = 0
function schedule(): void {
  if (!frame) frame = requestAnimationFrame(() => { frame = 0; read() })
}

let unsubscribe: (() => void) | null = null
let tick: ReturnType<typeof setInterval> | null = null
onMounted(() => {
  unsubscribe = bridge?.onScreenChange(schedule) ?? null
  tick = setInterval(() => (now.value = Date.now()), 1000)
  read()
})
onBeforeUnmount(() => {
  unsubscribe?.()
  if (frame) cancelAnimationFrame(frame)
  if (tick) clearInterval(tick)
})
</script>

<template>
  <div class="rich-progress" role="status" data-testid="rich-progress" data-copy-skip>
    <div class="rich-progress-head">
      <span class="rich-progress-dot" aria-hidden="true"></span>
      <span class="rich-progress-title">{{ $t('pane.rich.progress.title') }}</span>
      <span class="rich-progress-time" data-testid="rich-progress-time">{{ elapsed }}</span>
    </div>
    <div v-if="lines.length" class="rich-progress-screen" data-testid="rich-progress-screen"><div
      v-for="(line, i) in lines" :key="i" class="rich-progress-line"><RichLinkText :text="line" /></div></div>
  </div>
</template>

<style scoped>
.rich-progress {
  max-width: 880px;
  margin: 0 auto 20px;
  padding: 8px 10px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
}
.rich-progress-head {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
.rich-progress-dot {
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent-fg);
  animation: rich-progress-pulse 1.2s ease-in-out infinite;
}
@keyframes rich-progress-pulse { 50% { opacity: 0.3; } }
@media (prefers-reduced-motion: reduce) { .rich-progress-dot { animation: none; } }
.rich-progress-title { font-weight: 600; color: var(--text-primary); }
.rich-progress-time { font-variant-numeric: tabular-nums; }
.rich-progress-screen {
  margin-top: 6px;
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: 12px;
  line-height: 1.45;
  color: var(--text-secondary);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: text;
}
@container rich-view (min-width: 1400px) {
  .rich-progress { max-width: 800px; }
}
</style>
