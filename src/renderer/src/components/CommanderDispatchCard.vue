<script setup lang="ts">
// The dispatcher card (0.2.51, second batch): a child pane's commander chip
// opens it under the chip. Who dispatched this pane (the commander's body, or a
// child for a grandchild), the kickoff task, when, and Navide's detected state,
// with a way on to the commander's detail or the dispatching pane.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { useCommanders } from '../composables/useCommanders'
import { commanderStateClass, formatCommanderTime } from '../lib/commanderView'

const props = defineProps<{
  /** pane id → its name, when the tree has none. */
  paneName?: (paneId: string) => string
}>()
const emit = defineEmits<{ (e: 'focus-pane', paneId: string): void }>()

const { t } = useI18n()
const store = useCommanders()
const root = ref<HTMLElement | null>(null)

const card = computed(() => store.dispatchCard.value)
const mark = computed(() => (card.value ? store.paneMarks.value.get(card.value.paneId) ?? null : null))
const dispatcherName = computed(() => {
  const m = mark.value
  if (!m) return ''
  return m.dispatcherName || props.paneName?.(m.dispatcherPaneId) || m.dispatcherPaneId
})
/** The direct dispatcher is the commander itself, not a child in between. */
const byCommander = computed(() => {
  const m = mark.value
  return !!m && store.byId(m.commanderId)?.body?.pane_id === m.dispatcherPaneId
})
const style = computed(() => {
  const c = card.value
  if (!c) return {}
  const left = Math.max(8, Math.min(c.x, window.innerWidth - 328))
  return { top: `${c.y}px`, left: `${left}px` }
})

function close(): void {
  store.closeDispatchCard()
}
function openCommander(): void {
  const m = mark.value
  close()
  if (m) store.openDetail(m.commanderId)
}
function focusDispatcher(): void {
  const m = mark.value
  close()
  if (m?.dispatcherPaneId) emit('focus-pane', m.dispatcherPaneId)
}

function onPointerDown(e: PointerEvent): void {
  if (card.value && root.value && !root.value.contains(e.target as Node)) close()
}
function onKeydown(e: KeyboardEvent): void {
  if (card.value && e.key === 'Escape') close()
}
onMounted(() => {
  document.addEventListener('pointerdown', onPointerDown, true)
  document.addEventListener('keydown', onKeydown)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onPointerDown, true)
  document.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="card && mark"
      ref="root"
      class="cmd-dispatch-card"
      :style="style"
      role="dialog"
      :aria-label="t('commander.dispatch-card.aria')"
      data-testid="commander-dispatch-card"
    >
      <div class="dc-head">
        <span class="dc-icon" :style="{ background: mark.color || 'var(--accent-emphasis)' }" aria-hidden="true">{{ mark.icon || '◎' }}</span>
        <span v-truncate class="dc-name">{{ mark.commanderName }}</span>
        <span class="cmd-state-chip" :class="commanderStateClass(mark.state)">{{ t(`commander.state.${mark.state}`) }}</span>
      </div>
      <dl class="dc-kv">
        <dt>{{ t('commander.dispatch-card.dispatcher') }}</dt>
        <dd data-testid="commander-dispatch-card-dispatcher">
          {{ dispatcherName }}<span v-if="!byCommander" class="dc-muted"> · {{ t('commander.dispatch-card.via-child') }}</span>
        </dd>
        <template v-if="mark.openedAt">
          <dt>{{ t('commander.dispatch-card.opened') }}</dt>
          <dd>{{ formatCommanderTime(mark.openedAt) }}</dd>
        </template>
        <dt>{{ t('commander.dispatch-card.task') }}</dt>
        <dd class="dc-task" data-testid="commander-dispatch-card-task">{{ mark.task || t('commander.dispatch-card.no-task') }}</dd>
      </dl>
      <div class="dc-actions">
        <button class="dc-btn" data-testid="commander-dispatch-card-focus" @click="focusDispatcher">{{ t('commander.dispatch-card.focus-dispatcher') }}</button>
        <button class="dc-btn dc-btn--primary" data-testid="commander-dispatch-card-open" @click="openCommander">{{ t('commander.dispatch-card.open-commander') }}</button>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.cmd-dispatch-card {
  position: fixed;
  z-index: calc(var(--z-modal) + 80);
  width: 320px;
  box-sizing: border-box;
  background: var(--bg-overlay, var(--bg-base));
  border: 1px solid var(--border-default);
  border-radius: 10px;
  box-shadow: var(--shadow-lg, 0 8px 24px rgba(0, 0, 0, 0.35));
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  font-family: var(--font-ui);
  font-size: var(--font-xs);
  color: var(--text-primary);
  -webkit-app-region: no-drag;
}
.dc-head { display: flex; align-items: center; gap: 8px; min-width: 0; }
.dc-icon { width: 20px; height: 20px; border-radius: var(--radius-sm); display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; color: var(--text-on-emphasis); font-size: var(--font-2xs); }
.dc-name { flex: 1; min-width: 0; font-weight: 600; color: var(--text-bright); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.dc-kv { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 14px; margin: 0; }
.dc-kv dt { color: var(--text-secondary); }
.dc-kv dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
.dc-task { max-height: 6.5em; overflow: auto; white-space: pre-wrap; }
.dc-muted { color: var(--text-muted); }
.dc-actions { display: flex; justify-content: flex-end; gap: 8px; }
.dc-btn { height: 28px; box-sizing: border-box; background: var(--bg-base); color: var(--text-primary); border: 1px solid var(--border-default); border-radius: var(--radius-sm); padding: 0 12px; font-size: var(--font-xs); cursor: pointer; white-space: nowrap; }
.dc-btn:hover { background: var(--bg-subtle); }
.dc-btn--primary { background: var(--accent-emphasis); border-color: var(--accent-emphasis); color: var(--text-on-emphasis); }
</style>
