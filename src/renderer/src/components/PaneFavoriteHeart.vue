<script setup lang="ts">
/** The heart beside a pane's name — in its header, its sidebar row and its
 *  pane card. A hearted pane shows a filled heart everywhere; an unhearted one
 *  shows nothing until the pointer is over its row (the host reveals it with
 *  `:hover :deep(.pane-fav-heart)`), so the lists do not fill with outlines. */
defineProps<{ on: boolean }>()
const emit = defineEmits<{ (e: 'toggle'): void }>()
</script>

<template>
  <button
    type="button"
    :class="['pane-fav-heart', { on }]"
    :aria-pressed="on ? 'true' : 'false'"
    :aria-label="on ? $t('pane.favorite.remove') : $t('pane.favorite.add')"
    :title="on ? $t('pane.favorite.remove') : $t('pane.favorite.add')"
    data-testid="pane-fav-heart"
    draggable="false"
    @click.stop="emit('toggle')"
    @dblclick.stop
    @mousedown.stop
  >
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z" />
    </svg>
  </button>
</template>

<style scoped>
.pane-fav-heart {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 18px;
  height: 18px;
  /* In flow, an 18px button would make a list row taller than its text. */
  margin: -3px 0;
  padding: 0;
  border: none;
  background: none;
  border-radius: var(--radius-xs);
  color: var(--text-secondary);
  cursor: pointer;
  transition: color 0.15s, background-color 0.15s, opacity 0.15s;
}
.pane-fav-heart:not(.on):not(:focus-visible) {
  opacity: 0;
}
.pane-fav-heart svg {
  width: 12px;
  height: 12px;
  fill: none;
  stroke: currentColor;
  stroke-width: 2.2;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.pane-fav-heart.on {
  color: var(--danger-fg);
}
.pane-fav-heart.on svg {
  fill: currentColor;
}
.pane-fav-heart:hover {
  background: var(--bg-muted);
}
.pane-fav-heart:not(.on):hover {
  color: var(--text-primary);
}
.pane-fav-heart:focus-visible {
  outline: none;
  box-shadow: inset 0 0 0 2px var(--accent-focus);
}
</style>
