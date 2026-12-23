<script setup lang="ts">
// The model chip under the Formatted view's input box: the pane's current
// model (and effort), and a menu to switch it. The switch is cli_set_model's,
// asked of the backend (pane.set_model), so it is checked, persisted and
// audited the same way. A model picked while the CLI works waits for the turn
// to end (backend pane_model_queue): the chip shows it until then, and the menu
// can cancel it. A CLI with no model list offers the models this workspace used
// and a field for any other name.
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { i18n, vTruncate } from '@navide/plugin-ui/foundation'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { paneSendKey } from '../composables/usePaneSend'
import ComposerChip from './ComposerChip.vue'
import { queuedModel, queuedModelName, setQueuedModel, type QueuedModel } from '../lib/paneModelQueue'

interface ModelOptions {
  agent_key: string
  model: string
  effort: string
  supports_model: boolean
  efforts: string[]
  models: { id: string; label: string }[]
  listed: boolean
  /** Some rows come from the CLI's own model list, not only from this workspace. */
  offered?: boolean
  /** The model's name as the chat /model shows it, version included; "" on the default. */
  label?: string
  /** On the default: the model it is, named the same way; "" when not known yet. */
  default_label?: string
  /** The row the pane runs on. */
  current?: string
  /** A switch restarts the pane (the CLI cannot switch in place). */
  restarts?: boolean
  /** A switch waiting for this turn to end. */
  queued?: QueuedModel | null
}
interface SwitchAnswer { ok: boolean; queued?: boolean; error_code?: string; error?: string }

const ERROR_KEYS: Record<string, string> = {
  'pane-busy': 'pane.rich.model.error-busy',
  'model-unsupported': 'pane.rich.model.error-unsupported',
}

const props = defineProps<{
  /** In the pane's title bar instead of under the input: shown only where the
   *  CLI can switch, its name cut short to fit, its menu opening below. */
  inTitleBar?: boolean
}>()

// The app's i18n, not useI18n(): the title bar mounts this in every CLI pane,
// including hosts that install no i18n plugin.
const t = i18n.global.t
const bridge = inject(paneInputKey, null)
const send = inject(paneSendKey, null)

const options = ref<ModelOptions | null>(null)
const open = ref(false)
const switching = ref(false)
const error = ref('')
const effort = ref('')
const typed = ref('')
const root = ref<HTMLElement | null>(null)
const menu = ref<HTMLElement | null>(null)
/** Where the menu opens: above the chip, on the page (the dock scrolls and would cut it);
 *  below it in the title bar. */
const menuPos = ref<{ left?: number; right?: number; bottom?: number; top?: number }>({ left: 0, bottom: 0 })
/** The menu's widest (its CSS max-width), for keeping it on screen. */
const MENU_MAX_WIDTH = 320
const VIEWPORT_MARGIN = 4
const typedBox = ref<HTMLInputElement | null>(null)

const idle = computed(() => bridge?.displayStatus.value === 'idle')
const switchable = computed(() => !!options.value?.supports_model)

/** Claude's picker has a Default row too: it is the model of a pane opened on none. */
const rows = computed(() => {
  const o = options.value
  if (!o) return []
  // Rows read off the picker carry its own Default row.
  return o.listed && !o.models.some((m) => m.id === 'default')
    ? [{ id: 'default', label: t('pane.rich.model.default') }, ...o.models]
    : o.models
})
const currentId = computed(() =>
  options.value?.current || options.value?.model || (options.value?.listed ? 'default' : ''))

function labelFor(id: string): string {
  return rows.value.find((m) => m.id === id)?.label ?? id
}

/** The switch waiting for this turn to end, kept current by pane.model_queue events. */
const pending = computed(() => (bridge ? queuedModel(bridge.paneId) : undefined))

const label = computed(() => {
  const o = options.value
  if (!o) return ''
  if (switching.value) return t('pane.rich.model.switching')
  if (pending.value) return `⏳ ${queuedModelName(pending.value)}`
  const name = o.model && o.model !== 'default'
    ? o.label || labelFor(o.model)
    : o.default_label ? t('pane.rich.model.default-is', { model: o.default_label }) : t('pane.rich.model.default')
  return o.effort ? `${name} · ${o.effort}` : name
})
const title = computed(() => {
  if (!switchable.value) return label.value
  if (pending.value) return t('pane.rich.model.queued-title', { model: queuedModelName(pending.value) })
  return idle.value ? t('pane.rich.model.title') : t('pane.rich.model.wait')
})
/** Shown at all: a model to switch, or a known one to name. */
const shown = computed(() =>
  !!options.value && (switchable.value || (!props.inTitleBar && !!options.value.model)))

async function load(): Promise<void> {
  if (!send || !bridge) return
  try {
    const resp = await send('pane.model_options', { pane_id: bridge.paneId })
    if (resp.ok && resp.payload) {
      options.value = resp.payload as ModelOptions
      setQueuedModel(bridge.paneId, options.value.queued)
    }
  } catch {
    /* no backend: the chip stays hidden */
  }
}

function toggle(): void {
  if (open.value) return close()
  error.value = ''
  effort.value = options.value?.effort ?? ''
  typed.value = ''
  const rect = root.value?.getBoundingClientRect()
  if (rect) {
    // A title-bar chip near the window's right edge (a narrow pane there)
    // opens its menu leftwards, right-aligned with the chip, so it stays on screen.
    const fitsRight = rect.left + MENU_MAX_WIDTH + VIEWPORT_MARGIN <= window.innerWidth
    menuPos.value = !props.inTitleBar
      ? { left: rect.left, bottom: window.innerHeight - rect.top + 4 }
      : fitsRight
        ? { left: rect.left, top: rect.bottom + 4 }
        : { right: Math.max(VIEWPORT_MARGIN, window.innerWidth - rect.right), top: rect.bottom + 4 }
  }
  open.value = true
  document.addEventListener('mousedown', onOutside, true)
}

function close(): void {
  open.value = false
  document.removeEventListener('mousedown', onOutside, true)
}

function onOutside(e: MouseEvent): void {
  const t = e.target as Node
  if (!root.value?.contains(t) && !menu.value?.contains(t)) close()
}

async function choose(model: string): Promise<void> {
  const name = model.trim()
  if (!name || !send || !bridge || switching.value) return
  close()
  switching.value = true
  error.value = ''
  try {
    // Busy: the backend holds it until this turn ends (when_idle) instead of refusing.
    const resp = await send('pane.set_model', { pane_id: bridge.paneId, model: name, effort: effort.value, when_idle: true }, 60_000)
    const answer = resp.payload as SwitchAnswer | null
    if (!resp.ok || !answer?.ok) {
      const key = ERROR_KEYS[answer?.error_code ?? '']
      error.value = key ? t(key, { model: name }) : t('pane.rich.model.error', { model: name })
    }
  } catch {
    error.value = t('pane.rich.model.error', { model: name })
  } finally {
    switching.value = false
  }
  await load()
}

async function cancelQueued(): Promise<void> {
  if (!send || !bridge) return
  close()
  try {
    await send('pane.cancel_model_switch', { pane_id: bridge.paneId })
  } catch {
    /* no backend: the next load shows what still waits */
  }
  await load()
}

function onMenuKeydown(e: KeyboardEvent): void {
  if (e.key !== 'Escape') return
  e.preventDefault()
  e.stopPropagation()
  close()
}

watch(open, (now) => {
  if (now && options.value && !options.value.listed) void nextTick(() => typedBox.value?.focus())
})
// A turn may end on a switch made elsewhere (cli_set_model, /model in chat).
watch(idle, (now) => { if (now) void load() })
onMounted(load)
onBeforeUnmount(close)
</script>

<template>
  <div v-if="shown" ref="root" class="rich-model" :class="{ 'in-title-bar': inTitleBar, queued: !!pending }" :data-testid="inTitleBar ? 'pane-model' : 'rich-model'" @keydown="onMenuKeydown">
    <ComposerChip
      :label="label"
      :title="title"
      :interactive="switchable"
      :disabled="switching"
      :expanded="open"
      :data-testid="inTitleBar ? 'pane-model-chip' : 'rich-model-chip'"
      @click="toggle"
    />
    <span v-if="error" v-truncate class="rich-model-error" role="alert" data-testid="rich-model-error">{{ error }}</span>
    <Teleport to="body">
    <div
      v-if="open && options"
      ref="menu"
      class="rich-model-menu"
      role="menu"
      data-testid="rich-model-menu"
      :style="{
        ...(menuPos.right === undefined ? { left: `${menuPos.left}px` } : { right: `${menuPos.right}px` }),
        ...(menuPos.top === undefined ? { bottom: `${menuPos.bottom}px` } : { top: `${menuPos.top}px` }),
      }"
      @keydown="onMenuKeydown"
    >
      <p v-if="!idle" class="rich-model-head rich-model-busy" data-testid="rich-model-busy">{{ $t('pane.rich.model.wait') }}</p>
      <p v-if="!options.listed" class="rich-model-head">{{ $t(options.offered ? 'pane.rich.model.available' : 'pane.rich.model.used') }}</p>
      <button
        v-for="m in rows"
        :key="m.id"
        type="button"
        role="menuitemradio"
        class="rich-model-item"
        :aria-checked="m.id === currentId ? 'true' : 'false'"
        data-testid="rich-model-item"
        @click="choose(m.id)"
      ><span class="rich-model-mark" aria-hidden="true">{{ m.id === pending?.model ? '⏳' : m.id === currentId ? '✓' : '' }}</span><span v-truncate class="rich-model-name">{{ m.label }}</span><span v-if="m.id === pending?.model" class="rich-model-when">{{ $t('pane.rich.model.queued-row') }}</span></button>
      <p v-if="!options.listed && !options.models.length" class="rich-model-none">{{ $t('pane.rich.model.none') }}</p>
      <form v-if="!options.listed" class="rich-model-typed" @submit.prevent="choose(typed)">
        <input
          ref="typedBox"
          v-model="typed"
          class="rich-model-input"
          data-testid="rich-model-input"
          :placeholder="$t('pane.rich.model.other')"
          :aria-label="$t('pane.rich.model.other')"
          spellcheck="false"
          autocomplete="off"
        />
      </form>
      <button
        v-if="pending"
        type="button"
        role="menuitem"
        class="rich-model-item rich-model-cancel"
        data-testid="rich-model-cancel-queued"
        @click="cancelQueued"
      ><span class="rich-model-mark" aria-hidden="true">✕</span><span v-truncate class="rich-model-name">{{ $t('pane.rich.model.cancel-queued') }}</span></button>
      <p v-if="options.restarts" class="rich-model-note" data-testid="rich-model-restart-note">{{ $t('pane.rich.model.restart') }}</p>
      <template v-if="options.efforts.length">
        <p class="rich-model-head">{{ $t('pane.rich.model.effort') }}</p>
        <div class="rich-model-efforts" role="radiogroup" :aria-label="$t('pane.rich.model.effort')">
          <button
            v-for="e in ['', ...options.efforts]"
            :key="e"
            type="button"
            role="radio"
            class="rich-model-effort"
            :aria-checked="effort === e ? 'true' : 'false'"
            data-testid="rich-model-effort"
            @click="effort = e"
          >{{ e || $t('pane.rich.model.effort-default') }}</button>
        </div>
        <p v-if="!options.restarts && effort !== (options.effort ?? '')" class="rich-model-note">{{ $t('pane.rich.model.effort-restart') }}</p>
      </template>
    </div>
    </Teleport>
  </div>
</template>

<style scoped>
.rich-model {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
/* A long name is cut short (the chip's v-truncate) rather than widening the title bar. */
.rich-model.in-title-bar { flex: 0 1 auto; max-width: 160px; }
/* A switch waits for this turn to end. */
.rich-model.queued :deep(.composer-chip) {
  border-color: var(--attention-fg);
  background: color-mix(in srgb, var(--attention-fg) 10%, transparent);
}
.rich-model-error {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--danger-fg);
  font-size: var(--font-2xs);
}
.rich-model-menu {
  position: fixed;
  z-index: 1000;
  display: flex;
  flex-direction: column;
  min-width: 200px;
  max-width: min(320px, 90vw);
  max-height: 320px;
  overflow-y: auto;
  padding: 4px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-elevated);
  box-shadow: var(--shadow-popover);
  font-size: var(--font-xs);
}
.rich-model-head {
  margin: 6px 8px 2px;
  color: var(--text-secondary);
  font-size: var(--font-2xs);
}
.rich-model-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border: none;
  border-radius: var(--radius-xs);
  background: none;
  color: var(--text-primary);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.rich-model-item:hover,
.rich-model-item:focus-visible { outline: none; background: var(--bg-muted); }
.rich-model-mark { flex: none; width: 12px; color: var(--accent-fg); }
.rich-model-when { flex: none; color: var(--text-secondary); font-size: var(--font-2xs); }
.rich-model-busy { color: var(--attention-fg); }
.rich-model-cancel { margin-top: 2px; border-top: 1px solid var(--border-muted); border-radius: 0; }
.rich-model-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rich-model-none,
.rich-model-note {
  margin: 2px 8px 4px;
  color: var(--text-secondary);
  font-size: var(--font-2xs);
}
.rich-model-typed { margin: 4px; }
.rich-model-input {
  box-sizing: border-box;
  width: 100%;
  height: 24px;
  padding: 0 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-base);
  color: var(--text-primary);
  font: inherit;
}
.rich-model-input:focus { outline: none; border-color: var(--accent-focus); }
.rich-model-efforts { display: flex; flex-wrap: wrap; gap: 4px; margin: 2px 4px 4px; }
.rich-model-effort {
  height: 20px;
  padding: 0 8px;
  border: 1px solid var(--border-muted);
  border-radius: 999px;
  background: none;
  color: var(--text-secondary);
  font: inherit;
  font-size: var(--font-2xs);
  cursor: pointer;
}
.rich-model-effort[aria-checked='true'] { border-color: var(--accent-focus); color: var(--text-primary); }
</style>
