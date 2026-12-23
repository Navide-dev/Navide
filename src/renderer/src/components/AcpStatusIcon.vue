<script setup lang="ts">
// The status of an ACP tool call or plan step as an icon, its word in the
// tooltip and for screen readers: pending, in progress, done, failed.
import { computed } from 'vue'

const props = defineProps<{ status: string }>()

const kind = computed(() => {
  const s = props.status
  return s === 'in_progress' || s === 'completed' || s === 'failed' ? s : 'pending'
})
const label = computed(() => `pane.acp.status-${kind.value.replace('_', '-')}`)
</script>

<template>
  <span class="acp-status-icon" :data-status="kind" role="img" :aria-label="$t(label)" :title="$t(label)">
    <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
      <circle v-if="kind === 'pending'" cx="6" cy="6" r="4" />
      <circle v-else-if="kind === 'in_progress'" cx="6" cy="6" r="4" stroke-dasharray="18 8" />
      <path v-else-if="kind === 'completed'" d="M2.5 6.2l2.3 2.3 4.7-5" />
      <path v-else d="M3 3l6 6M9 3l-6 6" />
    </svg>
  </span>
</template>

<style scoped>
.acp-status-icon { display: inline-flex; flex: none; align-self: center; }
.acp-status-icon svg { fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.acp-status-icon[data-status='pending'] { color: var(--text-secondary); }
.acp-status-icon[data-status='in_progress'] { color: var(--accent-focus); }
.acp-status-icon[data-status='in_progress'] svg { animation: acp-status-spin 1.2s linear infinite; }
.acp-status-icon[data-status='completed'] { color: var(--success-fg); }
.acp-status-icon[data-status='failed'] { color: var(--danger-fg); }
@keyframes acp-status-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) {
  .acp-status-icon[data-status='in_progress'] svg { animation: none; }
}
</style>
