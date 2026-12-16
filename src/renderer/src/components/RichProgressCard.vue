<script setup lang="ts">
// The last item of the Formatted transcript while the CLI works and no live
// step shows it: the latest lines of what it wrote (its own input area,
// spinner, tips and key hints left out), with how long it has been at it, in
// the conversation's style: rows holding columns or a drawing stay fixed-width
// so they still line up. For a CLI whose log Navide cannot read this is its
// whole process, and the card says so. Read from the terminal's buffer once
// per frame while mounted; it is mounted only while it shows.
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { progressLines } from '../lib/richLiveScreen'
import { RICH_OUTPUT_VENDORS } from '../lib/richTurns'
import RichLinkText from './RichLinkText.vue'

const LINES = 6

const bridge = inject(paneInputKey, null)
const lines = ref<string[]>([])
/** Columns (two or more spaces inside the text) or box drawing: fixed width. */
const aligned = (line: string) => /[\u2500-\u257f]/.test(line) || /\S {2,}\S/.test(line.trim())
/** A CLI with no log to read steps from (Cursor's log holds only prompts). */
const screenOnly = computed(() => {
  const key = bridge?.agentKey.value ?? ''
  return !!key && key !== 'terminal' && (!RICH_OUTPUT_VENDORS.has(key) || key === 'cursor')
})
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
      <span class="rich-progress-title">{{ $t('pane.rich.process.working') }}</span>
      <span class="rich-progress-time" data-testid="rich-progress-time">{{ elapsed }}</span>
    </div>
    <p v-if="screenOnly" class="rich-progress-note" data-testid="rich-progress-note">{{ $t('pane.rich.progress.screen-only') }}</p>
    <div v-if="lines.length" class="rich-progress-screen" data-testid="rich-progress-screen"><div
      v-for="(line, i) in lines" :key="i" class="rich-progress-line" :class="{ aligned: aligned(line) }"><RichLinkText :text="line" /></div></div>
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
.rich-progress-note {
  margin: 6px 0 0;
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
.rich-progress-screen {
  margin-top: 6px;
  line-height: 1.6;
  color: var(--text-primary);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: text;
}
/* Columns and drawings line up only in a fixed-width font. */
.rich-progress-line.aligned {
  font-family: var(--pane-code-font-family, var(--font-mono, ui-monospace, monospace));
  font-size: calc(13px * var(--pane-code-scale, 1));
  white-space: pre;
  overflow-x: auto;
}
</style>
