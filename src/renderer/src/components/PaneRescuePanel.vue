<script setup lang="ts">
// Pane health check (plan_c798c5): the panes of this window that have
// stopped, why, and a Bring back per pane and for all. A pane only the user
// can fix says so; a finished one offers Close instead of Bring back.
import { computed, nextTick, ref, watch } from 'vue'

export interface PaneRescuePanelRow {
  paneId: string
  name: string
  workspaceLabel: string
  problems: string[]
  remedies: string[]
  needsUser: string[]
  waiting: string[]
  suggestClose: boolean
  /** Work still runs under it, so it is not restarted. */
  held: boolean
  missed: number
}

const props = defineProps<{
  open: boolean
  rows: PaneRescuePanelRow[]
  /** Panes being brought back right now. */
  busy: string[]
  scanning: boolean
}>()
const emit = defineEmits<{
  rescue: [paneId: string]
  keep: [paneId: string]
  rescueAll: []
  close: [paneId: string]
  focus: [paneId: string]
  refresh: []
  dismiss: []
}>()

const dialog = ref<HTMLDivElement | null>(null)
watch(
  () => props.open,
  async (open) => {
    if (!open) return
    await nextTick()
    dialog.value?.focus()
  },
  { immediate: true },
)

const rescuable = computed(() => props.rows.filter((r) => r.remedies.length > 0 && !r.suggestClose))
const isBusy = (id: string): boolean => props.busy.includes(id)
</script>

<template>
  <Teleport to="body">
    <div v-if="open" ref="dialog" class="pane-rescue-modal nv-modal-overlay" tabindex="-1" @keydown.esc="emit('dismiss')" @click.self="emit('dismiss')">
      <section class="pane-rescue-card nv-modal-shell" role="dialog" aria-modal="true" :aria-label="$t('rescue.panel.title')">
        <header class="head">
          <h2 v-truncate class="title">{{ $t('rescue.panel.title') }}</h2>
          <div class="head-actions">
            <button class="ghost" :disabled="scanning" @click="emit('refresh')">{{ scanning ? $t('rescue.panel.checking') : $t('rescue.panel.check-again') }}</button>
            <button class="primary" :disabled="!rescuable.length || busy.length > 0" @click="emit('rescueAll')">{{ $t('rescue.panel.rescue-all', { count: rescuable.length }) }}</button>
          </div>
        </header>
        <p v-if="!rows.length && !scanning" class="empty">{{ $t('rescue.panel.all-fine') }}</p>
        <ul v-else class="rows">
          <li v-for="row in rows" :key="row.paneId" class="row" :data-pane="row.paneId">
            <div class="who">
              <button v-truncate class="name" :title="$t('rescue.panel.show-pane')" @click="emit('focus', row.paneId)">{{ row.name }}</button>
              <span v-truncate class="ws">{{ row.workspaceLabel }}</span>
            </div>
            <div class="why">
              <span v-for="p in row.problems" :key="p" v-truncate class="chip" :class="{ user: row.needsUser.includes(p), wait: row.waiting.includes(p) }">{{ $t(`rescue.problem.${p}`) }}</span>
              <span v-if="row.missed" class="missed">{{ $t('rescue.panel.missed', { count: row.missed }) }}</span>
            </div>
            <div class="act">
              <template v-if="row.suggestClose">
                <span class="note">{{ $t('rescue.panel.work-done') }}</span>
                <button class="ghost" :disabled="isBusy(row.paneId)" @click="emit('keep', row.paneId)">{{ $t('rescue.panel.keep') }}</button>
                <button @click="emit('close', row.paneId)">{{ $t('rescue.panel.close') }}</button>
              </template>
              <button v-else-if="row.remedies.length" class="primary" :disabled="isBusy(row.paneId)" @click="emit('rescue', row.paneId)">
                {{ isBusy(row.paneId) ? $t('rescue.panel.rescuing') : $t('rescue.panel.rescue') }}
              </button>
              <span v-else-if="row.needsUser.length" class="note user">{{ $t('rescue.panel.needs-you') }}</span>
              <span v-else-if="row.held" class="note">{{ $t('rescue.panel.held') }}</span>
              <span v-else class="note">{{ $t('rescue.panel.waiting') }}</span>
            </div>
          </li>
        </ul>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.pane-rescue-modal {
  position: fixed;
  inset: 0;
  z-index: calc(var(--z-modal) + 20);
  display: grid;
  place-items: center;
  padding: 24px;
  background: var(--modal-backdrop);
  backdrop-filter: blur(var(--modal-backdrop-blur));
  -webkit-backdrop-filter: blur(var(--modal-backdrop-blur));
}
.pane-rescue-card {
  width: min(720px, 94vw);
  max-height: 80vh;
  display: flex;
  flex-direction: column;
  padding: 18px 20px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-lg);
  background: var(--bg-base);
  box-shadow: var(--shadow-modal);
}
.head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.head-actions { display: flex; gap: 8px; flex-shrink: 0; }
.title { margin: 0; font-size: 17px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.empty { margin: 8px 0 4px; color: var(--text-secondary); }
.rows { list-style: none; margin: 0; padding: 0; overflow: auto; display: grid; gap: 6px; }
.row {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1.6fr) auto;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border: 1px solid var(--border-subtle, var(--border-default));
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
}
.who { display: flex; flex-direction: column; min-width: 0; }
.name {
  all: unset;
  cursor: pointer;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.name:hover, .name:focus-visible { text-decoration: underline; }
.ws { font-size: 12px; color: var(--text-secondary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.why { display: flex; flex-wrap: wrap; gap: 4px; min-width: 0; }
.chip {
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 12px;
  background: var(--status-error-bg, var(--bg-hover));
  color: var(--text-primary);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.chip.user { background: var(--status-warn-bg, var(--bg-hover)); }
.chip.wait { background: var(--bg-hover); color: var(--text-secondary); }
.missed { font-size: 12px; color: var(--text-secondary); white-space: nowrap; }
.act { display: flex; align-items: center; gap: 6px; justify-content: flex-end; }
.note { font-size: 12px; color: var(--text-secondary); white-space: nowrap; }
.note.user { color: var(--status-warn, var(--text-primary)); }
button {
  min-height: 30px;
  padding: 0 12px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-primary);
  cursor: pointer;
  white-space: nowrap;
}
button.primary { background: var(--accent); border-color: var(--accent); color: var(--text-on-accent, #fff); }
button.ghost { background: transparent; }
button:disabled { opacity: 0.55; cursor: default; }
button:hover:not(:disabled), button:focus-visible { border-color: var(--accent-focus); }
</style>
