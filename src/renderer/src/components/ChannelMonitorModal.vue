<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { i18n, vTruncate } from '@navide/plugin-ui/foundation'
import type { ChannelBinding, ChannelOverviewBinding, ChannelsStore } from '../composables/useChannels'
import { formatChannelIdentity } from '../lib/channelIdentity'

/**
 * In-app overlay listing every pane↔channel link with its live status. Rows
 * come from the shared channels store, which the backend's channels.* events
 * already keep current, so this adds no polling of its own.
 */
const props = defineProps<{
  open: boolean
  store: ChannelsStore
  /** Display name for a pane id; the caller owns pane naming. */
  paneLabel: (paneId: string) => string
}>()
const emit = defineEmits<{
  (e: 'close'): void
  (e: 'focus-pane', paneId: string): void
}>()

const t = i18n.global.t

interface Row {
  binding: ChannelBinding
  /** The caller's name for the pane, as the disconnect request has always sent it. */
  paneName: string
  pane: string
  /** The backend's pane registry reports the pane closed (an orphan binding). */
  closed: boolean
  /** The pane was closed and its binding parked: the chat (or this row) can wake it back. */
  dormant: boolean
  channel: string
  status: string
  tone: 'ok' | 'warn' | 'err' | 'idle'
}

interface Group extends Row {
  /** Topics the backend auto-created for this pane's descendants; they go with its binding. */
  children: Row[]
}

const overviewKey = (b: ChannelBinding) => `${b.platform}\u0000${b.account}\u0000${b.pane_id}`
const chatKey = (b: ChannelBinding) => `${b.platform}\u0000${b.account}\u0000${b.chat_id}`

// The overview names panes from every window (this window's list only has its own)
// and carries each chat's title, so a row can show both ends of its link.
const overview = computed(() => {
  const bindings = new Map<string, ChannelOverviewBinding>()
  const chatTitles = new Map<string, string>()
  for (const bot of props.store.overview.value) {
    for (const chat of bot.chats) {
      for (const b of chat.bindings) {
        bindings.set(overviewKey(b), b)
        // A group the backend has no name for is stored under its id as the title.
        if (chat.title && chat.title !== chat.chat_id) chatTitles.set(chatKey(b), chat.title)
      }
    }
  }
  return { bindings, chatTitles }
})

function paneText(binding: ChannelBinding, local: string): { pane: string; closed: boolean } {
  const known = overview.value.bindings.get(overviewKey(binding))
  const closed = known ? !known.pane.exists : false
  const name = (local && local !== binding.pane_id ? local : '') || known?.pane.name || binding.title
  return { pane: name || t('channels.monitor.unnamed-pane'), closed }
}

function channelText(binding: ChannelBinding, state: ReturnType<ChannelsStore['accountState']>): string {
  const chat = overview.value.chatTitles.get(chatKey(binding)) || t('channels.monitor.chat-id', { id: binding.chat_id })
  // The title is the topic's name only when the link is to a topic; otherwise it is
  // just the pane name copied at bind time, which the first line already shows.
  const topic = binding.thread_id && binding.title ? binding.title : ''
  return formatChannelIdentity(binding, { t, state, chat, extra: [topic] }, 'full')
}

function toRow(binding: ChannelBinding): Row {
  const state = props.store.accountState(binding.platform, binding.account)
  const lifecycle = state?.status.lifecycle ?? 'stopped'
  let status: string
  let tone: Row['tone']
  if (state && !state.enabled) {
    status = t('channels.status.disabled')
    tone = 'idle'
  } else {
    status = t(`channels.lifecycle.${lifecycle}`)
    tone = lifecycle === 'ready' ? 'ok' : lifecycle === 'blocked' ? 'err' : lifecycle === 'stopped' ? 'idle' : 'warn'
  }
  const paneName = props.paneLabel(binding.pane_id)
  return {
    binding,
    paneName,
    ...paneText(binding, paneName),
    dormant: binding.state === 'dormant',
    channel: channelText(binding, state),
    status,
    tone,
  }
}

// An auto binding's parent may itself be an auto child (a grandchild pane), so each one
// is filed under the manual binding at the top of its parent chain. One whose chain
// breaks is only there until the backend releases it, and stays a row of its own.
const groups = computed<Group[]>(() => {
  const all = props.store.bindings.value
  const byPane = new Map(all.map((b) => [b.pane_id, b]))
  const rootOf = (b: ChannelBinding): ChannelBinding | undefined => {
    const seen = new Set<string>()
    let cur: ChannelBinding | undefined = b
    while (cur?.auto && cur.parent_pane_id && !seen.has(cur.pane_id)) {
      seen.add(cur.pane_id)
      cur = byPane.get(cur.parent_pane_id)
    }
    return cur && !cur.auto ? cur : undefined
  }
  const children = new Map<string, Row[]>()
  const tops: ChannelBinding[] = []
  for (const b of all) {
    const root = b.auto ? rootOf(b) : undefined
    if (root) children.set(root.pane_id, [...(children.get(root.pane_id) ?? []), toRow(b)])
    else tops.push(b)
  }
  return tops.map((b) => ({ ...toRow(b), children: children.get(b.pane_id) ?? [] }))
})

/** Closing a link cannot be undone (a dormant pane can never be woken again),
 *  so the button only opens a confirmation under its row. */
const confirming = ref<string | null>(null)

function onKeyDown(e: KeyboardEvent): void {
  if (e.key !== 'Escape' || !props.open) return
  if (confirming.value) confirming.value = null
  else emit('close')
}
watch(
  () => props.open,
  (open) => {
    confirming.value = null
    if (open) void props.store.loadOverview()
    if (open) window.addEventListener('keydown', onKeyDown)
    else window.removeEventListener('keydown', onKeyDown)
  },
  { immediate: true }
)
onBeforeUnmount(() => window.removeEventListener('keydown', onKeyDown))

function disconnect(row: Row): void {
  confirming.value = null
  void props.store.unbind(row.binding.pane_id, row.paneName)
}

/** Per binding: a wake in flight, and the backend's wording of the last refusal. */
const waking = reactive(new Set<string>())
const wakeErrors = reactive(new Map<string, string>())

async function wakeRow(row: Row): Promise<void> {
  const id = row.binding.pane_id
  if (waking.has(id)) return
  waking.add(id)
  wakeErrors.delete(id)
  try {
    const res = await props.store.wake(id)
    if (!res.ok) wakeErrors.set(id, res.error ?? '')
  } finally {
    waking.delete(id)
  }
}
</script>

<template>
  <div v-if="open" class="s-overlay nv-modal-overlay cmon-overlay" data-testid="channel-monitor" @click.self="emit('close')">
    <div class="cmon-modal nv-modal-shell" role="dialog" aria-modal="true" :aria-label="t('channels.monitor.title')">
      <button
        class="cmon-close"
        type="button"
        data-testid="channel-monitor-close"
        :title="t('channels.monitor.close')"
        @click="emit('close')"
      >✕</button>

      <header class="cmon-head">
        <span class="cmon-mark" aria-hidden="true">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 11.5a8.4 8.4 0 0 1-8.5 8.3 8.7 8.7 0 0 1-3.8-.9L3 21l1.8-5.1a8.1 8.1 0 0 1-.8-3.6A8.4 8.4 0 0 1 12.5 4 8.4 8.4 0 0 1 21 11.5z" />
            <path d="M8.5 12h.01M12.5 12h.01M16.5 12h.01" />
          </svg>
        </span>
        <div class="cmon-head-text">
          <h1 class="cmon-title">{{ t('channels.monitor.title') }}</h1>
        </div>
      </header>

      <p v-if="!groups.length" class="cmon-empty" data-testid="channel-monitor-empty">{{ t('channels.monitor.empty') }}</p>
      <ul v-else class="cmon-list">
        <li v-for="row in groups" :key="row.binding.pane_id" class="cmon-item">
          <div class="cmon-row" data-testid="channel-monitor-row">
            <button
              class="cmon-go"
              type="button"
              data-testid="channel-monitor-go"
              :title="t('channels.monitor.go-to', { pane: row.pane })"
              @click="emit('focus-pane', row.binding.pane_id)"
            >
              <span class="cmon-dot" :class="row.tone"></span>
              <span class="cmon-text">
                <span class="cmon-pane-line">
                  <span class="cmon-pane" v-truncate>{{ row.pane }}</span>
                  <span
                    v-if="row.dormant"
                    class="cmon-closed cmon-dormant"
                    data-testid="channel-monitor-dormant"
                    :title="t('channels.monitor.pane-dormant-hint')"
                  >{{ t('channels.monitor.pane-dormant') }}</span>
                  <span v-else-if="row.closed" class="cmon-closed">{{ t('channels.monitor.pane-closed') }}</span>
                </span>
                <span class="cmon-channel" v-truncate>{{ row.channel }}</span>
                <span
                  v-if="wakeErrors.get(row.binding.pane_id)"
                  class="cmon-wake-error"
                  data-testid="channel-monitor-wake-error"
                >{{ wakeErrors.get(row.binding.pane_id) }}</span>
              </span>
              <span class="cmon-status" :class="row.tone">{{ row.status }}</span>
            </button>
            <button
              v-if="row.dormant"
              class="cmon-unlink cmon-wake"
              type="button"
              data-testid="channel-monitor-wake"
              :disabled="waking.has(row.binding.pane_id)"
              :aria-label="t('channels.monitor.wake-label', { pane: row.pane, channel: row.channel })"
              @click="wakeRow(row)"
            >{{ waking.has(row.binding.pane_id) ? t('channels.monitor.waking') : t('channels.monitor.wake') }}</button>
            <button
              class="cmon-unlink"
              type="button"
              data-testid="channel-monitor-unlink"
              :aria-label="t('channels.monitor.disconnect-label', { pane: row.pane, channel: row.channel })"
              :aria-expanded="confirming === row.binding.pane_id"
              @click="confirming = row.binding.pane_id"
            >{{ t('channels.monitor.disconnect') }}</button>
          </div>
          <div
            v-if="confirming === row.binding.pane_id"
            class="cmon-confirm"
            role="alertdialog"
            :aria-label="t('channels.monitor.disconnect-label', { pane: row.pane, channel: row.channel })"
            data-testid="channel-monitor-unlink-confirm"
          >
            <p class="cmon-confirm-text">{{ t('channels.monitor.disconnect-confirm-text', { pane: row.pane, channel: row.channel }) }}</p>
            <div class="cmon-confirm-actions">
              <button
                class="cmon-unlink"
                type="button"
                data-testid="channel-monitor-unlink-cancel"
                @click="confirming = null"
              >{{ t('channels.monitor.disconnect-cancel') }}</button>
              <button
                class="cmon-unlink cmon-danger"
                type="button"
                data-testid="channel-monitor-unlink-confirm-button"
                @click="disconnect(row)"
              >{{ t('channels.monitor.disconnect-confirm') }}</button>
            </div>
          </div>
          <ul v-if="row.children.length" class="cmon-children">
            <li v-for="child in row.children" :key="child.binding.pane_id" class="cmon-row cmon-child" data-testid="channel-monitor-child">
              <button
                class="cmon-go"
                type="button"
                data-testid="channel-monitor-go"
                :title="t('channels.monitor.go-to', { pane: child.pane })"
                @click="emit('focus-pane', child.binding.pane_id)"
              >
                <span class="cmon-dot" :class="child.tone"></span>
                <span class="cmon-text">
                  <span class="cmon-pane-line">
                    <span class="cmon-pane" v-truncate>{{ child.pane }}</span>
                    <span v-if="child.closed" class="cmon-closed">{{ t('channels.monitor.pane-closed') }}</span>
                  </span>
                  <span class="cmon-channel" v-truncate>{{ child.channel }}</span>
                </span>
                <span class="cmon-auto" :title="t('channels.monitor.auto-child-hint')">{{ t('channels.monitor.auto-child') }}</span>
                <span class="cmon-status" :class="child.tone">{{ child.status }}</span>
              </button>
            </li>
          </ul>
        </li>
      </ul>
    </div>
  </div>
</template>

<style scoped>
.s-overlay {
  position: fixed;
  inset: 0;
  background: var(--modal-backdrop);
  backdrop-filter: blur(var(--modal-backdrop-blur));
  -webkit-backdrop-filter: blur(var(--modal-backdrop-blur));
  z-index: calc(var(--z-modal) + 120);
  display: flex;
  align-items: center;
  justify-content: center;
  -webkit-app-region: no-drag;
}
.cmon-modal {
  position: relative;
  background: var(--bg-base);
  color: var(--text-bright);
  border: 1px solid var(--border-muted);
  border-radius: 14px;
  width: min(520px, 92vw);
  max-height: 88vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  box-shadow: var(--shadow-modal);
  font-size: 13px;
  line-height: 1.6;
}
.cmon-close {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 30;
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border: none;
  background: var(--bg-base);
  color: var(--text-secondary);
  font-size: 14px;
  cursor: pointer;
  padding: 0;
  border-radius: 7px;
  line-height: 1;
}
.cmon-close:hover { background: var(--bg-muted); color: var(--text-bright); }
.cmon-close:focus-visible { outline: var(--focus-ring-brand); outline-offset: 2px; }
.cmon-head {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 18px 56px 14px 20px;
  background: var(--bg-base);
  border-bottom: 1px solid var(--border-muted);
}
.cmon-mark {
  flex-shrink: 0;
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: color-mix(in srgb, var(--brand-indigo) 10%, var(--bg-base));
  color: var(--brand-indigo);
}
.cmon-head-text { min-width: 0; }
.cmon-title { margin: 0; font-size: 16px; font-weight: 600; line-height: 1.35; }
.cmon-empty { margin: 0; padding: 36px 28px; text-align: center; color: var(--text-secondary); }
.cmon-list { list-style: none; margin: 0; padding: 14px 16px 18px; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.cmon-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-right: 10px;
  border: 1px solid var(--border-muted);
  border-radius: 10px;
  background: var(--bg-base);
  box-shadow: 0 1px 2px rgba(31, 35, 40, 0.04);
}
.cmon-go {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border: none;
  border-radius: 10px;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.cmon-go:hover { background: var(--bg-hover); }
.cmon-go:focus-visible { outline: var(--focus-ring-brand); outline-offset: 2px; }
.cmon-text { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.cmon-pane, .cmon-channel { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cmon-pane { font-weight: 600; }
.cmon-channel { color: var(--text-secondary); font-size: 12px; }
.cmon-pane-line { display: flex; align-items: center; gap: 6px; min-width: 0; }
.cmon-closed {
  flex-shrink: 0;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: 999px;
  background: var(--bg-muted);
  color: var(--text-secondary);
  font-size: 11px;
}
.cmon-dot { flex-shrink: 0; width: 8px; height: 8px; border-radius: 50%; background: var(--text-secondary); }
.cmon-dot.ok { background: var(--success-fg); box-shadow: 0 0 0 3px color-mix(in srgb, var(--success-fg) 16%, transparent); }
.cmon-dot.warn { background: var(--attention-fg); box-shadow: 0 0 0 3px color-mix(in srgb, var(--attention-fg) 16%, transparent); }
.cmon-dot.err { background: var(--danger-fg); box-shadow: 0 0 0 3px color-mix(in srgb, var(--danger-fg) 16%, transparent); }
.cmon-status {
  flex-shrink: 0;
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--bg-muted);
  font-size: 11.5px;
  font-weight: 500;
  color: var(--text-secondary);
}
.cmon-status.ok { color: var(--success-fg); background: color-mix(in srgb, var(--success-fg) 10%, var(--bg-base)); }
.cmon-status.warn { color: var(--attention-fg); background: color-mix(in srgb, var(--attention-fg) 12%, var(--bg-base)); }
.cmon-status.err { color: var(--danger-fg); background: color-mix(in srgb, var(--danger-fg) 10%, var(--bg-base)); }
.cmon-unlink {
  flex-shrink: 0;
  height: 28px;
  padding: 0 11px;
  border: 1px solid var(--border-default);
  border-radius: 7px;
  background: var(--bg-base);
  color: var(--text-secondary);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}
.cmon-unlink:hover {
  background: color-mix(in srgb, var(--danger-fg) 5%, var(--bg-base));
  border-color: color-mix(in srgb, var(--danger-fg) 35%, var(--bg-base));
  color: var(--danger-fg);
}
.cmon-unlink:focus-visible { outline: var(--focus-ring-brand); outline-offset: 2px; }
.cmon-wake { color: var(--brand-indigo); border-color: color-mix(in srgb, var(--brand-indigo) 35%, var(--bg-base)); }
.cmon-confirm {
  margin: 4px 0 0;
  padding: 10px 12px;
  border: 1px solid color-mix(in srgb, var(--danger-fg) 35%, var(--bg-base));
  border-radius: 10px;
  background: color-mix(in srgb, var(--danger-fg) 4%, var(--bg-base));
}
.cmon-confirm-text { margin: 0 0 8px; font-size: 12px; color: var(--text-primary); white-space: normal; }
.cmon-confirm-actions { display: flex; justify-content: flex-end; gap: 6px; }
.cmon-danger { background: var(--danger-emphasis); color: var(--text-on-emphasis); border-color: var(--danger-emphasis); font-weight: 600; }
.cmon-danger:hover {
  background: color-mix(in srgb, var(--danger-emphasis) 88%, black);
  border-color: color-mix(in srgb, var(--danger-emphasis) 88%, black);
  color: var(--text-on-emphasis);
}
.cmon-wake:hover {
  background: color-mix(in srgb, var(--brand-indigo) 8%, var(--bg-base));
  border-color: color-mix(in srgb, var(--brand-indigo) 35%, var(--bg-base));
  color: var(--brand-indigo);
}
.cmon-wake:disabled { cursor: progress; opacity: 0.7; }
.cmon-dormant { background: color-mix(in srgb, var(--brand-indigo) 10%, var(--bg-base)); color: var(--brand-indigo); }
.cmon-wake-error { color: var(--danger-fg); font-size: 12px; white-space: normal; }
.cmon-item { display: flex; flex-direction: column; gap: 4px; }
.cmon-children { list-style: none; margin: 0 0 0 22px; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.cmon-child { padding-right: 0; background: var(--bg-subtle); box-shadow: none; }
.cmon-auto {
  flex-shrink: 0;
  padding: 1px 8px;
  border: 1px solid transparent;
  border-radius: 999px;
  background: var(--bg-muted);
  color: var(--text-secondary);
  font-size: 11px;
}
</style>
