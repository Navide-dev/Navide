<script setup lang="ts">
// The Formatted view's counterpart of the CLI's "esc to interrupt" line: shown
// while the pane runs, with the sidebar's STOP button beside it. It reaches
// the CLI only through paneInputKey. Left-aligned: the stage's grid-size
// picker floats over a pane's bottom-right corner.
import { computed, inject } from 'vue'
import { paneInputKey } from '../composables/usePaneInputBridge'

const input = inject(paneInputKey, null)
const running = computed(() => input?.displayStatus.value === 'running')
</script>

<template>
  <div v-if="input && running" class="rich-interrupt" role="status" data-testid="rich-interrupt">
    <span class="rich-interrupt-dot" aria-hidden="true"></span>
    <span class="rich-interrupt-text">{{ $t('pane.rich.interrupt.running') }}</span>
    <button
      type="button"
      class="rich-interrupt-stop"
      data-testid="rich-interrupt-stop"
      :title="$t('pane.rich.interrupt.stop-title')"
      @click="input.stop()"
    >{{ $t('pane.rich.interrupt.stop') }}</button>
    <kbd class="rich-interrupt-hint">{{ $t('pane.rich.interrupt.hint') }}</kbd>
  </div>
</template>

<style scoped>
.rich-interrupt {
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: 880px;
  margin: 0 auto;
  padding: 6px 16px;
  border-top: 1px solid var(--border-muted);
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
.rich-interrupt-dot {
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent-fg);
  animation: rich-interrupt-pulse 1.2s ease-in-out infinite;
}
@keyframes rich-interrupt-pulse { 50% { opacity: 0.3; } }
@media (prefers-reduced-motion: reduce) { .rich-interrupt-dot { animation: none; } }
.rich-interrupt-text { flex: none; }
.rich-interrupt-hint {
  flex: none;
  font-family: inherit;
  font-size: var(--font-2xs);
  color: var(--text-secondary);
}
.rich-interrupt-stop {
  flex: none;
  height: 22px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-elevated);
  color: var(--text-primary);
  font-size: var(--font-2xs);
  padding: 0 10px;
  cursor: pointer;
}
.rich-interrupt-stop:hover { border-color: var(--accent-focus); }
</style>
