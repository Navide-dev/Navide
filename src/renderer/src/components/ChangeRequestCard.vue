<script setup lang="ts">
// One change an agent asked to make, waiting for the user: on top of the
// asking pane ('pane') or in the bell's popover ('bell'). The words are the
// chat card's own (the backend sends them); only the buttons, the list toggle
// and the age come from here.
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  CHANGE_FAILURE_REASONS,
  cardFor,
  type ChangeRequestActions,
  type ChangeRequestEntry,
} from '../composables/useChangeRequests'

const props = defineProps<{
  entry: ChangeRequestEntry
  actions: ChangeRequestActions
  variant: 'pane' | 'bell'
}>()

const { t, locale } = useI18n()

const id = computed(() => props.entry.request.request_id)
const card = computed(() => cardFor(props.entry.request, String(locale.value)))
const count = computed(() => props.entry.selected.length)
const locked = computed(() => props.entry.busy || props.entry.error === 'failed')
/** A failure says why when the user can do something about it. */
const errorText = computed(() => {
  if (props.entry.error !== 'failed') return t('change-card.error-send')
  const key = props.entry.reason ? CHANGE_FAILURE_REASONS[props.entry.reason] : undefined
  return key ? t(`change-card.${key}`) : t('change-card.error-failed')
})

const now = ref(Date.now())
let tick: ReturnType<typeof setInterval> | null = null
onMounted(() => {
  if (props.variant === 'bell') tick = setInterval(() => (now.value = Date.now()), 30_000)
})
onUnmounted(() => {
  if (tick !== null) clearInterval(tick)
})
const age = computed(() => {
  const minutes = Math.floor((now.value - props.entry.request.created_at * 1000) / 60_000)
  return minutes < 1 ? t('change-card.just-now') : t('change-card.minutes-ago', { n: minutes })
})

/** The plan document the request is about, for reading before answering. */
const openDoc = computed(() => props.entry.request.items?.find((item) => item.detail?.open_document)?.detail?.open_document ?? null)
function openDocument(): void {
  const doc = openDoc.value
  if (doc) void window.agentTeam?.openPlansWindow?.({ workspace_path: doc.workspace_path, rel_path: doc.rel_path })
}

/** Items under the sub-line each starts, when the card has two ways. */
function startsGroup(index: number): string {
  const items = card.value.items
  const group = items[index]?.group ?? ''
  return group && (index === 0 || items[index - 1]?.group !== group) ? group : ''
}
</script>

<template>
  <div
    class="cr-card"
    :class="`cr-${variant}`"
    role="group"
    :aria-label="card.title"
    data-testid="change-request-card"
    :data-request-id="id"
    @mousedown.stop
    @click.stop
  >
    <div class="cr-head">
      <span v-if="variant === 'bell'" class="cr-dot" />
      <div class="cr-text">
        <div v-for="(line, i) in card.lead ?? []" :key="`lead-${i}`" class="cr-line">{{ line }}</div>
        <div class="cr-title">{{ card.title }}</div>
        <div v-for="(line, i) in card.lines" :key="i" class="cr-line">{{ line }}</div>
      </div>
      <span v-if="variant === 'bell'" class="cr-age" data-testid="change-request-age">{{ age }}</span>
      <div v-else class="cr-actions">
        <button type="button" class="cr-link" data-act="toggle-list" @click="actions.toggleList(id)">
          {{ entry.expanded ? t('change-card.hide-list') : t('change-card.show-list') }}
        </button>
        <button v-if="openDoc" type="button" class="cr-link" data-act="open-document" @click="openDocument">
          {{ t('change-card.open-document') }}
        </button>
        <button type="button" class="cr-btn" data-act="reject" :disabled="locked" @click="actions.decide(id, false)">
          {{ t('change-card.reject') }}
        </button>
        <button
          type="button"
          class="cr-btn cr-primary"
          data-act="approve"
          :disabled="locked || count === 0"
          @click="actions.decide(id, true)"
        >{{ t('change-card.approve-count', { n: count }) }}</button>
      </div>
    </div>
    <div v-if="entry.expanded && card.items.length" class="cr-items">
      <template v-for="(item, i) in card.items" :key="item.id">
        <div v-if="startsGroup(i)" class="cr-group">{{ startsGroup(i) }}</div>
        <label class="cr-item" :class="{ 'cr-off': !entry.selected.includes(item.id) }">
          <input
            type="checkbox"
            :checked="entry.selected.includes(item.id)"
            :disabled="locked"
            :data-item-id="item.id"
            @change="actions.toggleItem(id, item.id)"
          />
          <span class="cr-item-text">
            <span class="cr-item-name">{{ item.lines[0] }}</span>
            <span v-for="(line, j) in item.lines.slice(1)" :key="j" class="cr-item-line">{{ line }}</span>
          </span>
        </label>
      </template>
    </div>
    <div v-for="(line, i) in card.notes ?? []" :key="`note-${i}`" class="cr-line cr-note">{{ line }}</div>
    <div v-if="entry.error" class="cr-error" role="alert" data-testid="change-request-error">
      {{ errorText }}
    </div>
    <div v-if="variant === 'bell'" class="cr-foot">
      <button type="button" class="cr-link" data-act="toggle-list" @click="actions.toggleList(id)">
        {{ entry.expanded ? t('change-card.hide-list') : t('change-card.show-list') }}
      </button>
      <button v-if="openDoc" type="button" class="cr-link" data-act="open-document" @click="openDocument">
        {{ t('change-card.open-document') }}
      </button>
      <button type="button" class="cr-btn" data-act="reject" :disabled="locked" @click="actions.decide(id, false)">
        {{ t('change-card.reject') }}
      </button>
      <button
        type="button"
        class="cr-btn cr-primary"
        data-act="approve"
        :disabled="locked || count === 0"
        @click="actions.decide(id, true)"
      >{{ t('change-card.approve-count', { n: count }) }}</button>
    </div>
  </div>
</template>

<style scoped>
.cr-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: var(--font-xs);
  color: var(--text-secondary);
}
.cr-pane {
  padding: 8px 10px;
  border: 1px solid var(--attention-muted);
  border-left: 3px solid var(--attention-fg);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--attention-fg) 10%, var(--bg-elevated));
  box-shadow: var(--shadow-popover);
}
.cr-bell {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border-muted);
}
.cr-head {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.cr-pane .cr-head {
  flex-wrap: wrap;
}
.cr-pane .cr-text {
  min-width: 160px;
}
.cr-pane .cr-actions {
  margin-left: auto;
}
.cr-dot {
  flex: none;
  width: 6px;
  height: 6px;
  margin-top: 5px;
  border-radius: 50%;
  background: var(--attention-fg);
}
.cr-text {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
.cr-title {
  font-weight: 600;
  color: var(--text-bright);
}
.cr-line {
  color: var(--text-secondary);
}
.cr-age {
  flex: none;
  color: var(--text-muted);
  font-size: var(--font-3xs);
}
.cr-actions,
.cr-foot {
  flex: none;
  display: flex;
  align-items: center;
  gap: 6px;
}
.cr-foot .cr-link {
  margin-right: auto;
}
.cr-link {
  background: none;
  border: 0;
  padding: 0;
  color: var(--accent-fg);
  font-size: var(--font-3xs);
  cursor: pointer;
}
.cr-link:hover { text-decoration: underline; }
.cr-btn {
  padding: 3px 10px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-hover);
  color: var(--text-bright);
  font-size: var(--font-xs);
  cursor: pointer;
}
.cr-btn.cr-primary {
  border-color: var(--accent-emphasis);
  background: var(--accent-emphasis);
  color: var(--text-on-emphasis);
  font-weight: 600;
}
.cr-btn:disabled {
  opacity: 0.5;
  cursor: default;
}
.cr-items {
  display: grid;
  gap: 2px 12px;
  max-height: 132px;
  overflow-y: auto;
  padding: 6px 8px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-elevated);
}
.cr-pane .cr-items {
  grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
}
.cr-bell .cr-items {
  grid-template-columns: 1fr;
  max-height: 170px;
}
.cr-group {
  grid-column: 1 / -1;
  color: var(--text-muted);
  font-size: var(--font-3xs);
}
.cr-item {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  min-width: 0;
  padding: 2px 0;
  cursor: pointer;
}
.cr-item input {
  flex: none;
  margin: 2px 0 0;
}
.cr-item-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow-wrap: anywhere;
}
.cr-item-name {
  color: var(--text-bright);
}
.cr-item-line {
  color: var(--text-muted);
  font-size: var(--font-3xs);
}
.cr-off .cr-item-name {
  color: var(--text-muted);
}
.cr-error {
  color: var(--danger-fg);
  font-size: var(--font-3xs);
}
</style>
