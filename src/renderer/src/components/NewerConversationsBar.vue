<script setup lang="ts">
import { vTruncate } from '@navide/plugin-ui/foundation'

// One line over the panes: how many wait for "which conversation?".
defineProps<{
  count: number
  /** Some of them have just one to go on in, so all of those can be taken at once. */
  canTakeAll: boolean
  /** "Take all" was used; what is left has several to choose from. */
  left: boolean
  busy: boolean
}>()

const emit = defineEmits<{ 'take-all': []; look: [] }>()
</script>

<template>
  <div class="newer-bar" role="status" data-testid="newer-bar">
    <span v-truncate class="newer-bar-text">{{ $t(left && !canTakeAll ? 'pane.newer.bar-left' : 'pane.newer.bar', { count }) }}</span>
    <span class="newer-bar-actions">
      <button v-if="count > 1 && canTakeAll" class="nv-btn nv-btn--primary" type="button" data-testid="newer-take-all" :disabled="busy" @click="emit('take-all')">{{ $t('pane.newer.take-all') }}</button>
      <button class="nv-btn" type="button" data-testid="newer-look" :disabled="busy" @click="emit('look')">{{ $t(count > 1 ? 'pane.newer.look-each' : 'pane.newer.look') }}</button>
    </span>
  </div>
</template>

<style scoped>
/* Where the text and the buttons do not fit side by side, the buttons go under it. */
.newer-bar,
.newer-bar-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.newer-bar {
  flex: none;
  margin-top: 8px;
  padding: 6px 12px;
  border: 1px solid var(--accent-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-selected);
  color: var(--text-bright);
  font-size: var(--font-xs);
}
.newer-bar-text {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
}
</style>
