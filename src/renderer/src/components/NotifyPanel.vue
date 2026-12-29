<script setup lang="ts">
// Notifications popover, anchored to the status-bar bell (same backdrop +
// fixed-card shape as ClockPanel). The two switches are the Settings →
// Notifications toggles; App.vue binds them to the shared prefs in
// useNotifyPrefs, so this component only renders and asks.
import { computed, onErrorCaptured, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ToggleSwitch from './settings/ToggleSwitch.vue'
import ChangeRequestCard from './ChangeRequestCard.vue'
import type { ChangeRequestActions, ChangeRequestEntry } from '../composables/useChangeRequests'

const props = defineProps<{
  systemNotify: boolean
  notifySound: boolean
  /** usePermissions' notifications status; 'not-applicable' hides the row. */
  permissionStatus: string
  /** Changes waiting for the user whose pane this window does not show. */
  changeRequests?: ChangeRequestEntry[]
  changeRequestActions?: ChangeRequestActions
}>()
const emit = defineEmits<{
  'update:systemNotify': [value: boolean]
  'update:notifySound': [value: boolean]
  'open-settings': []
  close: []
}>()

const { t } = useI18n()

// Every change waiting for the user is answered here, so one card that cannot
// be drawn must not take the others with it: it is left out, and said so.
const undrawn = ref(new Set<string>())
/** What Vue calls a failure while a component is set up or drawn (the words in
 *  development, the error-reference number in a build). */
const DRAW_FAILURE = /^(?:setup function|render function|component update)$|#runtime-(?:0|1|15)$/
onErrorCaptured((err, instance, info) => {
  const id = (instance?.$props as { entry?: ChangeRequestEntry } | undefined)?.entry?.request?.request_id
  if (typeof id !== 'string' || !DRAW_FAILURE.test(info)) return
  // eslint-disable-next-line no-console
  console.error('[notify] a change card could not be drawn', err)
  undrawn.value = new Set([...undrawn.value, id])
  return false
})
const drawnRequests = computed(() => (props.changeRequests ?? []).filter((entry) => !undrawn.value.has(entry.request.request_id)))
const someUndrawn = computed(() => (props.changeRequests ?? []).some((entry) => undrawn.value.has(entry.request.request_id)))

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') emit('close')
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <div class="nt-backdrop" @click="emit('close')" />
  <div class="nt-pop nv-popover" :class="{ 'nt-wide': changeRequests?.length }" @click.stop>
    <div class="nt-head">
      <span class="nt-head-title">{{ t('settings.nav.notifications') }}<span
        v-if="changeRequests?.length"
        class="nt-count"
        data-testid="notify-request-count"
      >{{ changeRequests.length }}</span></span>
      <button class="nt-btn" data-act="close" :title="t('notifyBar.close')" @click="emit('close')">✕</button>
    </div>
    <div v-if="changeRequests?.length && changeRequestActions" class="nt-requests" data-testid="notify-requests">
      <div v-if="someUndrawn" class="nt-unshown" data-testid="notify-requests-unshown">{{ t('announce.unshown') }}</div>
      <ChangeRequestCard
        v-for="entry in drawnRequests"
        :key="entry.request.request_id"
        :entry="entry"
        :actions="changeRequestActions"
        variant="bell"
      />
    </div>
    <div class="nt-rows">
      <div class="nt-row" data-row="system-notify">
        <span class="nt-k">{{ t('settings.general.system-notify') }}</span>
        <ToggleSwitch
          :model-value="systemNotify"
          :aria-label="t('settings.general.system-notify')"
          @update:model-value="emit('update:systemNotify', $event)"
        />
      </div>
      <div class="nt-row" data-row="notify-sound">
        <span class="nt-k">{{ t('settings.general.notify-sound') }}</span>
        <ToggleSwitch
          :model-value="notifySound"
          :aria-label="t('settings.general.notify-sound')"
          @update:model-value="emit('update:notifySound', $event)"
        />
      </div>
    </div>
    <div class="nt-foot">
      <span
        v-if="permissionStatus !== 'not-applicable'"
        class="nt-perm"
        :class="{ 'nt-denied': permissionStatus === 'denied' }"
        data-row="permission"
      >{{ t('notifyBar.permission-line', {
        label: t('settings.general.notify-permission'),
        status: t(`settings.general.notify-permission-status.${permissionStatus}`),
      }) }}</span>
      <button class="nt-link" data-act="open-settings" @click="emit('open-settings')">{{ t('notifyBar.open-settings') }} ›</button>
    </div>
  </div>
</template>

<style scoped>
.nt-backdrop {
  position: fixed;
  inset: 0;
  z-index: 999;
}
.nt-pop {
  position: fixed;
  right: 8px;
  bottom: 30px;
  z-index: 1000;
  width: 300px;
  border-radius: var(--radius-popover);
  background: var(--bg-subtle);
  border: 1px solid var(--border-muted);
  box-shadow: var(--shadow-popover);
  font-size: var(--font-xs);
  color: var(--text-secondary);
}
.nt-pop.nt-wide {
  width: 340px;
}
.nt-count {
  display: inline-block;
  margin-left: 6px;
  padding: 0 6px;
  border-radius: 8px;
  background: var(--attention-subtle);
  color: var(--attention-fg);
  font-size: var(--font-3xs);
  font-weight: 600;
}
.nt-requests {
  max-height: min(60vh, 520px);
  overflow-y: auto;
  border-bottom: 1px solid var(--border-muted);
}
.nt-unshown {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border-muted);
  color: var(--text-muted);
}
.nt-requests > :deep(.cr-card:last-child) {
  border-bottom: 0;
}
.nt-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border-muted);
}
.nt-head-title {
  flex: 1;
  min-width: 0;
  font-weight: 600;
  color: var(--text-bright);
}
.nt-btn {
  flex: none;
  background: var(--bg-hover);
  color: var(--text-secondary);
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  padding: 2px 7px;
  font-size: var(--font-3xs);
  cursor: pointer;
}
.nt-btn:hover { color: var(--text-bright); }
.nt-rows {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
}
.nt-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.nt-k {
  flex: 1;
  min-width: 0;
}
.nt-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-top: 1px solid var(--border-muted);
}
.nt-perm {
  min-width: 0;
  color: var(--text-muted);
  font-size: var(--font-3xs);
}
.nt-perm.nt-denied { color: var(--attention-fg); }
.nt-link {
  flex: none;
  margin-left: auto;
  background: none;
  border: 0;
  padding: 0;
  color: var(--accent-fg);
  font-size: var(--font-3xs);
  cursor: pointer;
}
.nt-link:hover { text-decoration: underline; }
</style>
