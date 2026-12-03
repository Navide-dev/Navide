<script setup lang="ts">
// The status bar's memory pressure item (plan mac-1129_572d9a S1): the
// backend's normal / warning / critical level, with the reading in its title.
// Hidden while the monitor is off (Settings → General) or before the first
// answer. Read-only: it never reclaims or stops anything; a click opens the
// CLI resources popover, where the user can reclaim panes (or, with no panes,
// sees its empty state).
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { useBackend } from '../composables/useBackend'
import { formatBytes, parseResourceState, type ResourceState } from '../lib/resourceLevel'

const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send' | 'on' | 'status'>
  /** A narrow status bar: a normal reading shrinks to its dot. Warning and
   *  critical keep their words at every width. */
  compact?: boolean
}>()
const emit = defineEmits<{ open: [] }>()
const { t } = useI18n()
const state = ref<ResourceState | null>(null)
let off: (() => void) | undefined

async function load(): Promise<void> {
  try {
    const resp = await props.backend.send('resource.current', {})
    if (resp.ok) state.value = parseResourceState(resp.payload)
  } catch {
    // Advisory: the item stays as it was until the next answer or event.
  }
}

onMounted(() => {
  off = props.backend.on('resource.level_changed', (raw) => {
    const next = parseResourceState(raw)
    if (next) state.value = next
  })
  if (props.backend.status.value === 'connected') void load()
})
watch(() => props.backend.status.value, (s) => {
  if (s === 'connected') void load()
})
onBeforeUnmount(() => off?.())

const title = computed(() => {
  const s = state.value?.sample
  if (!s) return t('resource.title-empty')
  return t('resource.machine-title', {
    available: formatBytes(s.available_bytes),
    total: formatBytes(s.total_bytes),
    swap: formatBytes(s.swap_used_bytes),
    load: typeof s.load1 === 'number' ? s.load1.toFixed(1) : '–',
  })
})
</script>

<template>
  <span
    v-if="state && state.enabled"
    class="sb-item sb-clickable sb-memlevel"
    :class="`sb-memlevel-${state.level}`"
    role="button"
    tabindex="0"
    :title="title"
    :aria-label="`${t('resource.label')}: ${t(`resource.level.${state.level}`)}`"
    data-testid="resource-level"
    @click="emit('open')"
    @keydown.enter="emit('open')"
  >
    <span class="sb-memlevel-dot" />
    <template v-if="!(compact && state.level === 'normal')">{{ t('resource.label') }} {{ t(`resource.level.${state.level}`) }}</template>
  </span>
</template>

<style scoped>
.sb-memlevel-dot {
  width: 6px;
  height: 6px;
  flex-shrink: 0;
  border-radius: 50%;
  background: var(--success-fg, #3fb950);
}
.sb-memlevel-warning { color: var(--attention-fg, #d29922); }
.sb-memlevel-warning .sb-memlevel-dot { background: var(--attention-fg, #d29922); }
.sb-memlevel-critical { color: var(--danger, #c0392b); font-weight: 600; }
.sb-memlevel-critical .sb-memlevel-dot { background: var(--danger, #c0392b); }
</style>
