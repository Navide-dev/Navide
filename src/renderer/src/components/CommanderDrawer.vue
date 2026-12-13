<script setup lang="ts">
// The commander settings drawer (0.2.51, second batch), opened from the chip or
// the identity row on the commander's own pane. It slides over the right edge
// of the main stage so the pane stays in view: name, duty, stall minutes, the
// memory file (view and edit), a summary of the bindings, and downgrade.
// Memory stays on this machine: the backend writes it 0600 and masks anything
// credential-shaped, and no sync scope carries it.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { useCommanders } from '../composables/useCommanders'
import { useDialogFocus } from '../composables/useDialogFocus'
import type { CommanderFields } from '../lib/commander'

const { t } = useI18n()
const store = useCommanders()

const root = ref<HTMLElement | null>(null)
const open = computed(() => !!store.drawerId.value)
const commander = computed(() => store.byId(store.drawerId.value))

// Drafts: null means "unchanged, show the live value".
const nameDraft = ref<string | null>(null)
const dutyDraft = ref<string | null>(null)
const stallDraft = ref<number | null>(null)
const memoryDraft = ref<string | null>(null)
/** The memory file as last read or written; null until loaded. */
const memory = ref<string | null>(null)
const saved = ref(false)
const masked = ref(false)
const confirmingDowngrade = ref(false)

function reset(): void {
  nameDraft.value = null
  dutyDraft.value = null
  stallDraft.value = null
  memoryDraft.value = null
  memory.value = null
  saved.value = false
  masked.value = false
  confirmingDowngrade.value = false
}

async function loadMemory(id: string): Promise<void> {
  const answer = await store.getDetail(id)
  if (store.drawerId.value === id && answer) memory.value = answer.memory
}

watch(() => store.drawerId.value, (id, previous) => {
  if (id !== previous) reset()
  if (id) void loadMemory(id)
}, { immediate: true })

function draft<T>(r: { value: T | null }, live: () => T) {
  return computed({
    get: () => r.value ?? live(),
    set: (v: T) => { r.value = v; saved.value = false; masked.value = false },
  })
}
const nameValue = draft(nameDraft, () => commander.value?.name ?? '')
const dutyValue = draft(dutyDraft, () => commander.value?.duty ?? '')
const stallValue = draft(stallDraft, () => commander.value?.stall_minutes ?? 20)
const memoryValue = draft(memoryDraft, () => memory.value ?? '')

const changes = computed<CommanderFields>(() => {
  const c = commander.value
  const out: CommanderFields = {}
  if (!c) return out
  if (nameDraft.value !== null && nameDraft.value.trim() && nameDraft.value.trim() !== c.name) out.name = nameDraft.value.trim()
  if (dutyDraft.value !== null && dutyDraft.value !== c.duty) out.duty = dutyDraft.value
  if (stallDraft.value !== null && Number(stallDraft.value) !== c.stall_minutes) out.stall_minutes = Number(stallDraft.value)
  return out
})
const memoryChanged = computed(() => memoryDraft.value !== null && memory.value !== null && memoryDraft.value !== memory.value)
const dirty = computed(() => Object.keys(changes.value).length > 0 || memoryChanged.value)

async function save(): Promise<void> {
  const c = commander.value
  if (!c || !dirty.value) return
  if (Object.keys(changes.value).length) {
    if (!(await store.update(c.id, changes.value))) return
    nameDraft.value = null
    dutyDraft.value = null
    stallDraft.value = null
  }
  if (memoryChanged.value) {
    const answer = await store.writeMemory(c.id, memoryDraft.value ?? '')
    if (!answer) return
    memory.value = answer.memory
    memoryDraft.value = null
    masked.value = answer.masked
  }
  saved.value = true
}

async function downgrade(): Promise<void> {
  const c = commander.value
  if (!c) return
  if (!confirmingDowngrade.value) {
    confirmingDowngrade.value = true
    return
  }
  confirmingDowngrade.value = false
  if (await store.downgrade(c.id)) close()
}

function close(): void {
  store.drawerId.value = ''
}
function onKeydown(e: KeyboardEvent): void {
  if (e.key === 'Escape') {
    e.preventDefault()
    close()
  }
}

function kindLabel(kind: string): string {
  return kind === 'channel_binding' ? t('commander.drawer.kind-chat')
    : kind === 'scheduler_job' ? t('commander.drawer.kind-schedule') : kind
}

// ── Placement over the right edge of the main stage ─────────────────────────
const box = ref<Record<string, string>>({})
function place(): void {
  const stage = document.querySelector('.stage')
  if (!stage) {
    box.value = {}
    return
  }
  const r = stage.getBoundingClientRect()
  const width = Math.min(440, Math.max(300, r.width - 24))
  box.value = {
    top: `${r.top + 8}px`,
    left: `${r.right - width - 8}px`,
    width: `${width}px`,
    height: `${Math.max(240, r.height - 16)}px`,
  }
}
watch(open, (v) => { if (v) void nextTick(place) }, { immediate: true })
onMounted(() => window.addEventListener('resize', place))
onBeforeUnmount(() => window.removeEventListener('resize', place))

useDialogFocus(root)
</script>

<template>
  <Teleport to="body">
    <aside
      v-if="open && commander"
      ref="root"
      class="cmd-drawer"
      :class="{ 'cmd-drawer--full': !box.top }"
      :style="box"
      role="dialog"
      :aria-label="t('commander.drawer.aria', { name: commander.name })"
      data-testid="commander-drawer"
      tabindex="-1"
      @keydown="onKeydown"
    >
      <header class="dr-head">
        <span class="dr-icon" :style="{ background: commander.color || 'var(--accent-emphasis)' }" aria-hidden="true">{{ commander.icon || '◎' }}</span>
        <div class="dr-title">
          <span class="dr-name" v-truncate>{{ t('commander.drawer.title', { name: commander.name }) }}</span>
          <span class="dr-sub">{{ t('commander.drawer.subtitle') }}</span>
        </div>
        <button class="dr-close" :title="t('commander.detail.close')" :aria-label="t('commander.detail.close')" data-testid="commander-drawer-close" @click="close">✕</button>
      </header>

      <div class="dr-body">
        <label class="dr-label" for="dr-name">{{ t('commander.drawer.name') }}</label>
        <input id="dr-name" v-model="nameValue" class="dr-input" data-testid="commander-drawer-name" maxlength="64" />

        <label class="dr-label" for="dr-duty">{{ t('commander.detail.duty-label') }}</label>
        <textarea id="dr-duty" v-model="dutyValue" class="dr-input dr-textarea" rows="3" data-testid="commander-drawer-duty" :placeholder="t('commander.detail.duty-placeholder')"></textarea>

        <div class="dr-row">
          <label class="dr-label" for="dr-stall">{{ t('commander.detail.stall-minutes') }}</label>
          <input id="dr-stall" v-model.number="stallValue" class="dr-input dr-input--num" type="number" min="1" max="1440" data-testid="commander-drawer-stall" />
        </div>

        <h3 class="dr-section">{{ t('commander.detail.bindings-title') }}</h3>
        <ul v-if="commander.bindings.length" class="dr-bindings" data-testid="commander-drawer-bindings">
          <li v-for="b in commander.bindings" :key="`${b.kind}:${b.ref_id}`">
            <span class="dr-kind">{{ kindLabel(b.kind) }}</span>
            <span class="dr-binding-label" v-truncate>{{ b.label }}</span>
            <span class="dr-binding-state" :class="{ paused: b.paused }">{{ b.paused ? t('commander.detail.binding-paused') : t('commander.detail.binding-active') }}</span>
          </li>
        </ul>
        <p v-else class="dr-muted">{{ t('commander.detail.bindings-empty') }}</p>

        <h3 class="dr-section">
          {{ t('commander.drawer.memory') }}
          <span class="dr-muted">{{ t('commander.identity.memory', { count: commander.memory_lines ?? 0 }) }}</span>
        </h3>
        <textarea
          v-model="memoryValue"
          class="dr-input dr-textarea dr-memory"
          rows="8"
          data-testid="commander-drawer-memory"
          :disabled="memory === null"
          :placeholder="memory === null ? t('commander.drawer.memory-loading') : t('commander.detail.memory-empty')"
        ></textarea>
        <p class="dr-note" data-testid="commander-drawer-local">{{ t('commander.drawer.memory-local') }}</p>
        <p v-if="masked" class="dr-note dr-note--warn" data-testid="commander-drawer-masked">{{ t('commander.drawer.memory-masked') }}</p>
      </div>

      <p v-if="store.opError.value" class="dr-error">{{ store.opError.value }}</p>
      <footer class="dr-foot">
        <button
          class="dr-btn"
          :class="{ 'dr-btn--danger': confirmingDowngrade }"
          data-testid="commander-drawer-downgrade"
          :title="t('commander.detail.downgrade-hint')"
          :disabled="store.busy.value"
          @click="downgrade"
        >{{ confirmingDowngrade ? t('commander.detail.confirm-again') : t('commander.detail.downgrade') }}</button>
        <span v-if="saved" class="dr-muted">{{ t('commander.detail.saved') }}</span>
        <button
          class="dr-btn dr-btn--primary"
          data-testid="commander-drawer-save"
          :disabled="store.busy.value || !dirty"
          @click="save"
        >{{ t('commander.detail.save') }}</button>
      </footer>
    </aside>
  </Teleport>
</template>

<style scoped>
.cmd-drawer {
  position: fixed;
  z-index: calc(var(--z-modal) + 90);
  background: var(--bg-base);
  border: 1px solid var(--border-default);
  border-radius: 10px;
  box-shadow: var(--shadow-lg, 0 8px 24px rgba(0, 0, 0, 0.35));
  display: flex;
  flex-direction: column;
  overflow: hidden;
  -webkit-app-region: no-drag;
  outline: none;
  /* Teleported to <body>, outside the app root that sets the UI font. */
  font-family: var(--font-ui);
  color: var(--text-primary);
}
.cmd-drawer--full { top: var(--titlebar-height, 0px); right: 0; bottom: 0; width: min(440px, 100vw); }
.dr-head { display: flex; align-items: center; gap: 10px; padding: 14px 16px 10px; }
.dr-icon { width: 32px; height: 32px; border-radius: var(--radius-md); display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; color: var(--text-on-emphasis); font-size: var(--font-md); }
.dr-title { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.dr-name { font-size: var(--font-md); font-weight: 700; color: var(--text-bright); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.dr-sub { font-size: var(--font-2xs); color: var(--text-secondary); }
.dr-close { background: none; border: none; color: var(--text-secondary); cursor: pointer; font-size: var(--font-md); padding: 2px 6px; align-self: flex-start; }
.dr-body { flex: 1; min-height: 0; overflow: auto; padding: 4px 16px 12px; display: flex; flex-direction: column; gap: 6px; }
.dr-label { font-size: var(--font-xs); color: var(--text-secondary); margin-top: 6px; }
.dr-row { display: flex; align-items: center; gap: 10px; margin-top: 6px; }
.dr-row .dr-label { margin: 0; }
.dr-input { width: 100%; box-sizing: border-box; background: var(--bg-subtle); color: var(--text-primary); border: 1px solid var(--border-default); border-radius: var(--radius-sm); padding: 8px 12px; font: inherit; font-size: var(--font-xs); }
.dr-input--num { width: 80px; }
.dr-textarea { resize: vertical; line-height: var(--lh-base); }
.dr-memory { font-family: var(--font-mono); font-size: var(--font-2xs); min-height: 120px; }
.dr-section { margin: 12px 0 2px; font-size: var(--font-xs); font-weight: 600; color: var(--text-secondary); display: flex; align-items: baseline; gap: 8px; }
.dr-bindings { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.dr-bindings li { display: flex; align-items: center; gap: 10px; font-size: var(--font-xs); min-width: 0; }
.dr-kind { flex-shrink: 0; display: inline-flex; align-items: center; height: 20px; box-sizing: border-box; font-size: var(--font-2xs); color: var(--accent-fg); background: var(--accent-subtle); border-radius: var(--radius-sm); padding: 0 8px; }
.dr-binding-label { flex: 1; min-width: 0; }
.dr-binding-state { flex-shrink: 0; font-size: var(--font-2xs); color: var(--success-fg); }
.dr-binding-state.paused { color: var(--text-muted); }
.dr-muted { color: var(--text-muted); font-size: var(--font-2xs); font-weight: 400; margin: 0; }
.dr-note { color: var(--text-secondary); font-size: var(--font-2xs); margin: 2px 0 0; line-height: var(--lh-base); }
.dr-note--warn { color: var(--attention-fg); }
.dr-error { color: var(--danger-fg); font-size: var(--font-xs); padding: 0 16px 6px; margin: 0; }
.dr-foot { display: flex; align-items: center; gap: 10px; padding: 10px 16px 14px; border-top: 1px solid var(--border-muted); }
.dr-foot .dr-muted { margin-left: auto; }
.dr-foot .dr-btn--primary { margin-left: auto; }
.dr-foot .dr-muted + .dr-btn--primary { margin-left: 0; }
.dr-btn { height: 28px; box-sizing: border-box; background: var(--bg-base); color: var(--text-primary); border: 1px solid var(--border-default); border-radius: var(--radius-sm); padding: 0 12px; font-size: var(--font-xs); cursor: pointer; white-space: nowrap; }
.dr-btn:hover:not(:disabled) { background: var(--bg-muted); }
.dr-btn:disabled { opacity: 0.5; cursor: default; }
.dr-btn--primary { background: var(--accent-emphasis); border-color: var(--accent-emphasis); color: var(--text-on-emphasis); }
.dr-btn--danger { border-color: var(--danger-fg); color: var(--danger-fg); }
</style>
