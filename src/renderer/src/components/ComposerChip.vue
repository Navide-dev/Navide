<script setup lang="ts">
// One label in the row under a pane's input box (ComposerMeta): the
// Formatted view's model chip, an ACP pane's current mode. Display-only by
// default; `interactive` makes it a button that opens whatever its parent
// shows (a menu), and draws a caret. Shared so every pane's row looks alike.
import { vTruncate } from '@navide/plugin-ui/foundation'

defineProps<{
  label: string
  /** Tooltip; the label itself when omitted. */
  title?: string
  /** A button (with a caret) instead of a plain label. */
  interactive?: boolean
  disabled?: boolean
  /** For a chip that opens a menu: whether it is open (aria-expanded). */
  expanded?: boolean
}>()
defineEmits<{ click: [e: MouseEvent] }>()
</script>

<template>
  <button
    v-if="interactive"
    type="button"
    class="composer-chip interactive"
    :title="title ?? label"
    :disabled="disabled"
    aria-haspopup="menu"
    :aria-expanded="expanded ? 'true' : 'false'"
    @click="$emit('click', $event)"
  ><slot name="leading" /><span v-truncate class="composer-chip-label">{{ label }}</span><span class="composer-chip-caret" aria-hidden="true">▾</span></button>
  <span v-else class="composer-chip" :title="title ?? label"><slot name="leading" /><span v-truncate class="composer-chip-label">{{ label }}</span></span>
</template>

<style scoped>
.composer-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: 0 1 auto;
  min-width: 0;
  max-width: 100%;
  height: 20px;
  padding: 0 8px;
  border: 1px solid var(--border-muted);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: var(--font-2xs);
  line-height: 1;
  white-space: nowrap;
}
.composer-chip-label { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.composer-chip-caret { flex: none; font-size: 0.85em; opacity: 0.8; }
.composer-chip.interactive { cursor: pointer; }
.composer-chip.interactive:hover:not(:disabled),
.composer-chip.interactive[aria-expanded='true'] { border-color: var(--accent-focus); color: var(--text-primary); }
.composer-chip.interactive:focus-visible { outline: none; box-shadow: 0 0 0 1px var(--accent-focus); }
.composer-chip:disabled { cursor: default; opacity: 0.55; }
</style>
