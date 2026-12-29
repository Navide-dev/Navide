<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { i18n, vTruncate } from '@navide/plugin-ui/foundation'
import { conversationRows, conversationTime, firstRows, type NewerCardState } from '../lib/newerConversations'

// Asks which conversation a pane goes on in, inside that pane. Presentation
// only: useNewerConversations owns the state and what an answer does.
const props = defineProps<{
  paneId: string
  card: NewerCardState
  running: boolean
}>()

const emit = defineEmits<{
  choose: [sessionId: string]
  keep: []
  more: []
  close: []
}>()

const selectedId = ref('')
const picking = ref(props.card.mode === 'pick')
// The "⋯" menu asks for the list while the card is already open.
watch(() => props.card.mode, (mode) => { if (mode === 'pick') picking.value = true })
const showAll = ref(false)

const locale = computed(() => String(i18n.global.locale.value))
const rows = computed(() => conversationRows(props.card.entry))
const listed = computed(() => (showAll.value ? rows.value : firstRows(props.card.entry)))
const newest = computed(() => props.card.entry.newer[0])
/** False again when the picked one turned out to be gone and left the list. */
const usable = computed(() => rows.value.some((row) => row.session_id === selectedId.value))

function showMore(): void {
  showAll.value = true
  emit('more')
}
</script>

<template>
  <div class="newer-layer">
    <div
      class="newer-card"
      role="group"
      data-testid="newer-card"
      @click.stop
      @mousedown.stop
      @contextmenu.stop
      @keydown.esc.stop="emit('close')"
    >
      <button class="newer-close" type="button" :aria-label="$t('action.close')" @click="emit('close')">✕</button>

      <template v-if="card.mode === 'none'">
        <div class="newer-title">{{ $t('pane.newer.none') }}</div>
        <div class="newer-time">{{ conversationTime(card.entry.current.last_at, locale) }} <span class="newer-current">{{ $t('pane.newer.current') }}</span></div>
        <q v-if="card.texts[card.entry.current.session_id]" v-truncate class="newer-said" :lang="locale">{{ card.texts[card.entry.current.session_id] }}</q>
      </template>

      <template v-else-if="picking">
        <div class="newer-title">{{ $t('pane.newer.pick-title', { count: rows.length }) }}</div>
        <label
          v-for="row in listed"
          :key="row.session_id"
          class="newer-row"
          :class="{ selected: row.session_id === selectedId }"
        >
          <input v-model="selectedId" type="radio" :name="`newer-${paneId}`" :value="row.session_id" :disabled="card.busy">
          <span class="newer-row-main">
            <span class="newer-row-head">{{ conversationTime(row.last_at, locale) }} <span v-if="row.session_id === card.entry.current.session_id" class="newer-current">{{ $t('pane.newer.current') }}</span></span>
            <q v-if="card.texts[row.session_id]" v-truncate class="newer-said" :lang="locale">{{ card.texts[row.session_id] }}</q>
          </span>
        </label>
        <button v-if="listed.length < rows.length" class="newer-more" type="button" @click="showMore">{{ $t('label.load-more') }}</button>
        <div class="newer-note">{{ $t('pane.newer.kept') }}<template v-if="running"> {{ $t('pane.newer.when-free') }}</template></div>
        <div class="newer-actions">
          <button class="nv-btn nv-btn--primary" type="button" data-testid="newer-use" :disabled="!usable || card.busy" @click="emit('choose', selectedId)">{{ $t('pane.newer.use-selected') }}</button>
        </div>
      </template>

      <template v-else>
        <div class="newer-title">{{ $t('pane.newer.title') }}</div>
        <template v-if="card.mode === 'offer'">
          <div class="newer-time">{{ conversationTime(newest.last_at, locale) }}</div>
          <q v-if="card.texts[newest.session_id]" v-truncate class="newer-said" :lang="locale">{{ card.texts[newest.session_id] }}</q>
          <div v-if="running" class="newer-note">{{ $t('pane.newer.when-free') }}</div>
        </template>
        <div class="newer-actions">
          <button v-if="card.mode === 'offer'" class="nv-btn nv-btn--primary" type="button" data-testid="newer-continue" :disabled="card.busy" @click="emit('choose', newest.session_id)">{{ $t('pane.newer.continue') }}</button>
          <button v-else class="nv-btn nv-btn--primary" type="button" data-testid="newer-pick" :disabled="card.busy" @click="picking = true">{{ $t('pane.newer.pick') }}</button>
          <button class="nv-btn" type="button" data-testid="newer-keep" :disabled="card.busy" @click="emit('keep')">{{ $t('pane.newer.keep') }}</button>
        </div>
      </template>

      <div v-if="card.error" class="newer-error" role="alert">{{ $t(`pane.newer.error-${card.error}`, { name: card.heldBy }) }}</div>
    </div>
  </div>
</template>

<style scoped>
/* Over the pane without covering it: clicks beside the card reach what is under. */
.newer-layer {
  position: absolute;
  inset: 0;
  z-index: 11;
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: var(--newer-layer-top, 40px) 12px 12px;
  pointer-events: none;
  container: newer-layer / size;
}
/* Centred, but never over the grid's layout bar (App.vue) at the bottom: that
   needs 48px, 12 of them the layer's own padding. */
.newer-layer::before,
.newer-layer::after { content: ''; flex: 1 1 0; }
.newer-layer::after { min-height: 36px; }
.newer-card {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 8px;
  box-sizing: border-box;
  flex: 0 1 auto;
  min-height: 0;
  width: min(440px, 100%);
  overflow-y: auto;
  padding: 14px 16px;
  background: var(--bg-base);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-popover);
  color: var(--text-primary);
  font-size: var(--font-xs);
  pointer-events: auto;
}
.newer-close {
  position: absolute;
  top: 8px;
  right: 8px;
  padding: 2px 6px;
  border: none;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
}
.newer-close:hover { background: var(--bg-muted); color: var(--text-bright); }
.newer-title { padding-right: 24px; font-size: var(--font-sm); font-weight: 600; color: var(--text-bright); }
.newer-time,
.newer-note { color: var(--text-secondary); }
.newer-said {
  display: -webkit-box;
  overflow: hidden;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}
.newer-row {
  display: flex;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  cursor: pointer;
}
.newer-row:hover { border-color: var(--accent-muted); }
.newer-row.selected { border-color: var(--accent-fg); background: var(--bg-selected); }
.newer-row input { flex: none; margin: 2px 0 0; }
.newer-row-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.newer-row-head { font-weight: 600; }
.newer-current {
  padding: 0 6px;
  border: 1px solid var(--border-default);
  border-radius: 10px;
  color: var(--text-secondary);
  font-size: var(--font-3xs);
  font-weight: 400;
}
.newer-more {
  align-self: flex-start;
  padding: 0;
  border: none;
  background: none;
  color: var(--accent-fg);
  font-size: var(--font-xs);
  cursor: pointer;
}
.newer-card > * { flex-shrink: 0; }
/* Held at the bottom of the card while the rest scrolls. */
.newer-actions { position: sticky; bottom: 0; display: flex; flex-wrap: wrap; gap: 8px; background: var(--bg-base); }
/* Over the card's padding, so that nothing shows under the buttons. */
.newer-actions:last-child { bottom: -14px; margin-bottom: -14px; padding-bottom: 14px; }
.newer-error { color: var(--danger-fg); }
/* A very small pane keeps the time and the buttons. */
@container newer-layer (max-height: 200px) {
  .newer-said { display: none; }
}
/* Smaller still: the title, and the buttons in one row beside the close button. */
@container newer-layer (max-height: 120px) {
  .newer-card { gap: 4px; padding: 8px 12px; }
  .newer-close { top: 4px; z-index: 1; }
  .newer-error { order: -1; }
  .newer-actions { flex-wrap: nowrap; padding: 4px 20px 0 0; }
  .newer-actions:last-child { bottom: -8px; margin-bottom: -8px; padding-bottom: 8px; }
  .newer-actions .nv-btn { min-width: 0; padding-inline: min(12px, 3%); white-space: normal; }
}
/* And narrow: two rows of words in a button still fit. */
@container newer-layer (max-height: 120px) and (max-width: 220px) {
  .newer-actions .nv-btn { padding-block: 3px; font-size: var(--font-2xs); }
}
</style>
