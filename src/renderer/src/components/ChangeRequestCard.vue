<script setup lang="ts">
// One change an agent asked to make, waiting for the user: in the bell's
// popover ('bell'), or on top of the asking pane ('pane') while its CLI has
// not started. The words are the
// chat card's own (the backend sends them); only the buttons, the list toggle
// and the age come from here.
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  CHANGE_FAILURE_REASONS,
  ON_PANE_KINDS,
  cardFor,
  shownPaneName,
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
const root = ref<HTMLElement | null>(null)
const rejectButton = ref<HTMLButtonElement | null>(null)
onMounted(() => {
  // A start in a new folder: a key pressed without reading the card starts
  // nothing. Focus the user has elsewhere stays there.
  if (props.variant === 'pane' && props.entry.request.kind === 'folder.start') {
    const at = document.activeElement
    if (!at || at === document.body || root.value?.closest('[data-pane-id]')?.contains(at)) rejectButton.value?.focus()
  }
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

/** A line naming an address (a URL) stands in the grey box, the rest as text. */
const ADDRESS = /\b(?:https?|wss?):\/\/\S/i
const textLines = computed(() => card.value.lines.filter((line) => !ADDRESS.test(line)))
const addressLines = computed(() => card.value.lines.filter((line) => ADDRESS.test(line)))
const warning = computed(() => {
  const w = card.value.warning
  return w && w.text && ['danger', 'warn', 'info'].includes(w.tone) ? w : null
})
/** Deleting, revoking or unpairing (the card says so; a card that does not, by its kind). */
const DESTRUCTIVE_KIND = /\.(?:remove|delete|purge|revoke|unpair|yank)/
/** A change that can't be taken back: the go-ahead button is red, unless the
 *  card warns of something milder. */
const redApprove = computed(() =>
  (card.value.destructive ?? DESTRUCTIVE_KIND.test(props.entry.request.kind)) &&
  (!warning.value || warning.value.tone === 'danger'))
/** The card's own words, counted for the ticked items; without them the count. */
const approveLabel = computed(() => {
  const { approve_label: label, approve_label_template: template } = card.value
  const total = card.value.items.length
  if (label && (total === 0 || count.value === total)) return label
  if (template) return template.split('{n}').join(String(count.value))
  return t('change-card.approve-count', { n: count.value })
})
/** The longest "Requested by …" line shown. */
const REQUESTED_BY_MAX = 80
/** The pane that asked, when this window has it to go to from that line. */
const askingPane = computed(() => props.actions.askingPane(props.entry.request))
/** Who asked, in the bell (on its pane the pane says it): the card's own words
 *  ('' when it names no one), else the request's pane name; a folder's start,
 *  whose card names no one, else this window's name for the pane. */
const requestedBy = computed(() => {
  if (props.variant !== 'bell') return ''
  const own = card.value.requested_by
  const start = ON_PANE_KINDS.has(props.entry.request.kind)
  if (typeof own === 'string' && (own || !start)) return own ? shownPaneName(own, REQUESTED_BY_MAX) : ''
  const given = props.entry.request.requester?.pane_name
  const name = shownPaneName(given || (start && askingPane.value ? props.actions.paneName(askingPane.value) : ''))
  return name ? t('change-card.requested-by', { pane: name }) : ''
})
const rejectLabel = computed(() => card.value.reject_label || t('change-card.reject'))

/** Items under the sub-line each starts, when the card has two ways. */
function startsGroup(index: number): string {
  const items = card.value.items
  const group = items[index]?.group ?? ''
  return group && (index === 0 || items[index - 1]?.group !== group) ? group : ''
}
</script>

<template>
  <div
    ref="root"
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
        <button
          v-if="requestedBy && askingPane"
          type="button"
          class="cr-who cr-who-go"
          data-act="show-pane"
          data-testid="change-request-requested-by"
          @click="actions.showPane(askingPane)"
        >{{ requestedBy }}</button>
        <div v-else-if="requestedBy" class="cr-who" data-testid="change-request-requested-by">{{ requestedBy }}</div>
        <div v-for="(line, i) in card.lead ?? []" :key="`lead-${i}`" class="cr-line">{{ line }}</div>
        <div class="cr-title">{{ card.title }}</div>
        <div v-for="(line, i) in textLines" :key="i" class="cr-line">{{ line }}</div>
      </div>
      <span v-if="variant === 'bell'" class="cr-age" data-testid="change-request-age">{{ age }}</span>
    </div>
    <div v-if="card.destination || addressLines.length" class="cr-dest" data-testid="change-request-destination">
      <div v-if="card.destination" class="cr-dest-line">{{ card.destination }}</div>
      <div v-for="(line, i) in addressLines" :key="i" class="cr-dest-line">{{ line }}</div>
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
    <div
      v-if="warning"
      class="cr-warning"
      :class="`cr-warning-${warning.tone}`"
      :role="warning.tone === 'info' ? undefined : 'note'"
      data-testid="change-request-warning"
      :data-tone="warning.tone"
    >
      <div v-if="warning.tone === 'danger'" class="cr-warning-title">{{ t('change-card.security-warning') }}</div>
      <div class="cr-warning-text">{{ warning.text }}</div>
    </div>
    <div v-if="entry.error" class="cr-error" role="alert" data-testid="change-request-error">
      {{ errorText }}
    </div>
    <div class="cr-actions">
      <button
        type="button"
        class="cr-btn cr-primary"
        :class="{ 'cr-danger': redApprove }"
        data-act="approve"
        :disabled="locked || count === 0"
        @click="actions.decide(id, true)"
      >{{ approveLabel }}</button>
      <button ref="rejectButton" type="button" class="cr-btn" data-act="reject" :disabled="locked" @click="actions.decide(id, false)">
        {{ rejectLabel }}
      </button>
      <span class="cr-links">
        <button type="button" class="cr-link" data-act="toggle-list" @click="actions.toggleList(id)">
          {{ entry.expanded ? t('change-card.hide-list') : t('change-card.show-list') }}
        </button>
        <button v-if="openDoc" type="button" class="cr-link" data-act="open-document" @click="openDocument">
          {{ t('change-card.open-document') }}
        </button>
      </span>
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
  font-size: var(--font-sm);
  color: var(--text-bright);
}
.cr-who {
  color: var(--accent-fg);
  font-size: var(--font-3xs);
  font-weight: 600;
}
.cr-who-go {
  display: block;
  background: none;
  border: 0;
  padding: 0;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}
.cr-who-go:hover {
  text-decoration: underline;
}
.cr-line {
  color: var(--text-secondary);
}
.cr-age {
  flex: none;
  color: var(--text-muted);
  font-size: var(--font-3xs);
}
.cr-dest {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: var(--radius-sm);
  background: var(--bg-muted);
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: var(--font-3xs);
  color: var(--text-primary);
  overflow-wrap: anywhere;
}
.cr-warning {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
}
.cr-warning-danger {
  border-color: var(--danger-muted);
  background: var(--danger-subtle);
  color: var(--danger-fg);
}
.cr-warning-danger .cr-warning-title {
  font-weight: 600;
}
.cr-warning-warn {
  border-color: var(--attention-muted);
  background: var(--attention-subtle);
  color: var(--attention-fg);
}
/* Info is a plain grey line, no box. */
.cr-warning-info {
  padding: 0;
  color: var(--text-muted);
}
.cr-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.cr-actions .cr-btn {
  flex: 1 1 0;
  min-width: 0;
}
/* On its pane the card can be taller than the room it has there, which
   scrolls (TerminalPane's .pane-change-requests): its buttons stay at the
   bottom of what shows, over what scrolls behind them. The margins give back
   the gap and padding the band covers. */
.cr-pane .cr-actions {
  position: sticky;
  bottom: 0;
  z-index: 1;
  margin: -6px -10px -8px;
  padding: 6px 10px 8px;
  background: color-mix(in srgb, var(--attention-fg) 10%, var(--bg-elevated));
}
.cr-links {
  flex: none;
  display: flex;
  gap: 8px;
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
  padding: 6px 12px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-hover);
  color: var(--text-bright);
  font-size: var(--font-xs);
  font-weight: 600;
  cursor: pointer;
}
.cr-btn.cr-primary {
  border-color: var(--accent-emphasis);
  background: var(--accent-emphasis);
  color: var(--text-on-emphasis);
  font-weight: 600;
}
.cr-btn.cr-primary.cr-danger {
  border-color: var(--danger-emphasis);
  background: var(--danger-emphasis);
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
