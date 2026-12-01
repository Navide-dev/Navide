<script setup lang="ts">
// A group chat's panel (0.2.52): the header (members, commander, this hour's
// usage), the thread (messages, PASS lines, system notices) and the user's
// composer with @-completion. The settings drawer changes the budget, the
// commander, what happens when the commander goes offline, each member's mode,
// and deletes the chat.
//
// The chat relays only: nothing here changes a member pane's permissions,
// account or mode — "mention" mode is which messages reach it, nothing more.
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { useGroupChats } from '../composables/useGroupChats'
import { useDialogFocus } from '../composables/useDialogFocus'
import {
  USER_SENDER,
  budgetRatio,
  completeMention,
  mentionQuery,
  type GroupMemberMode,
  type GroupMessage,
  type GroupOfflinePolicy,
} from '../lib/groupChat'

const emit = defineEmits<{ (e: 'focus-pane', paneId: string): void }>()

const { t } = useI18n()
const store = useGroupChats()

const root = ref<HTMLElement | null>(null)
const input = ref<HTMLTextAreaElement | null>(null)
const threadEl = ref<HTMLElement | null>(null)
const draft = ref('')
const settingsOpen = ref(false)
const confirmDelete = ref(false)
const mentionIndex = ref(0)

const chat = store.current
const open = computed(() => !!chat.value)
useDialogFocus(root, () => input.value)

const names = computed(() => new Map((chat.value?.members ?? []).map((m) => [m.pane_id, m.name])))

function senderName(m: GroupMessage): string {
  if (m.sender === USER_SENDER) return t('groupChat.thread.you')
  if (!m.sender) return t('groupChat.thread.system')
  return m.sender_name || names.value.get(m.sender) || m.sender
}

function time(m: GroupMessage): string {
  const d = new Date(m.created_at * 1000)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

const usagePct = computed(() => (chat.value ? Math.round(budgetRatio(chat.value) * 100) : 0))

const commanderLabel = computed(() => {
  const c = chat.value
  if (!c || !c.commander_kind) return t('groupChat.commander.none')
  const name = names.value.get(c.commander_pane) || t('groupChat.commander.title')
  return c.commander_online ? name : t('groupChat.commander.offline', { name })
})

const mentionCandidates = computed(() => {
  const q = mentionQuery(draft.value)
  if (q === null || !chat.value) return []
  const lower = q.toLowerCase()
  return chat.value.members.filter((m) => m.name && m.name.toLowerCase().startsWith(lower)).slice(0, 6)
})
watch(mentionCandidates, () => { mentionIndex.value = 0 })

function pickMention(name: string): void {
  draft.value = completeMention(draft.value, name)
  void nextTick(() => input.value?.focus())
}

async function send(): Promise<void> {
  const c = chat.value
  if (!c || !draft.value.trim() || store.busy.value) return
  if (await store.post(c.id, draft.value)) draft.value = ''
}

function onComposerKey(e: KeyboardEvent): void {
  const list = mentionCandidates.value
  if (list.length) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      const step = e.key === 'ArrowDown' ? 1 : -1
      mentionIndex.value = (mentionIndex.value + step + list.length) % list.length
      return
    }
    if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
      e.preventDefault()
      pickMention(list[mentionIndex.value].name)
      return
    }
  }
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    void send()
  }
}

function onKeydown(e: KeyboardEvent): void {
  if (e.key === 'Escape') {
    e.stopPropagation()
    close()
  }
}

function close(): void {
  settingsOpen.value = false
  confirmDelete.value = false
  store.close()
}

// Keep the newest message in view as the thread grows.
watch(() => store.thread.value.length, async () => {
  await nextTick()
  const el = threadEl.value
  if (el) el.scrollTop = el.scrollHeight
})

// ── settings ──
const budget = ref(50_000)
const policy = ref<GroupOfflinePolicy>('free')
const commanderChoice = ref('')
watch(() => [chat.value?.id, settingsOpen.value], () => {
  const c = chat.value
  if (!c) return
  budget.value = c.budget_per_hour
  policy.value = c.offline_policy
  commanderChoice.value = c.commander_kind === 'commander' ? `commander:${c.commander_ref}` : (c.commander_kind === 'pane' ? c.commander_ref : '')
}, { immediate: true })

async function saveSettings(): Promise<void> {
  const c = chat.value
  if (!c) return
  const changes: Record<string, unknown> = { budget_per_hour: Number(budget.value), offline_policy: policy.value }
  const choice = commanderChoice.value
  if (choice.startsWith('commander:')) {
    changes.commander_kind = 'commander'
    changes.commander_ref = choice.slice('commander:'.length)
  } else if (choice) {
    changes.commander_kind = 'pane'
    changes.commander_ref = choice
  } else {
    changes.commander_kind = ''
    changes.commander_ref = ''
  }
  if (await store.update(c.id, changes)) settingsOpen.value = false
}

async function setMode(paneId: string, mode: GroupMemberMode): Promise<void> {
  const c = chat.value
  if (c) await store.setMembers(c.id, { modes: { [paneId]: mode } })
}

async function removeChat(): Promise<void> {
  const c = chat.value
  if (c) await store.remove(c.id)
  confirmDelete.value = false
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open && chat" class="gcp-backdrop" @mousedown.self="close">
      <div
        ref="root"
        class="gcp"
        role="dialog"
        aria-modal="true"
        :aria-label="chat.name"
        data-testid="group-chat-panel"
        @keydown="onKeydown"
      >
        <header class="gcp-hdr">
          <span class="gcp-hash" aria-hidden="true">#</span>
          <div class="gcp-title">
            <span class="gcp-name" v-truncate>{{ chat.name }}</span>
            <span class="gcp-meta">
              {{ t('groupChat.panel.members', { count: chat.members.length }) }}
              · <span :class="{ 'gcp-warn': chat.commander_kind && !chat.commander_online }" data-testid="group-chat-commander">{{ t('groupChat.panel.commander', { name: commanderLabel }) }}</span>
              <template v-if="chat.quiet"> · {{ t('groupChat.quiet') }}</template>
            </span>
          </div>
          <div class="gcp-usage" :title="t('groupChat.usage.title', { used: chat.used_last_hour.toLocaleString(), total: chat.budget_per_hour.toLocaleString() })" data-testid="group-chat-usage">
            <span class="gcp-usage-label">{{ t('groupChat.usage.label', { pct: usagePct }) }}</span>
            <span class="gcp-usage-bar"><span class="gcp-usage-fill" :class="{ high: usagePct >= 80 }" :style="{ width: usagePct + '%' }"></span></span>
          </div>
          <button type="button" class="gcp-icon-btn" :aria-pressed="settingsOpen" :title="t('groupChat.settings.title')" data-testid="group-chat-settings" @click="settingsOpen = !settingsOpen">⚙</button>
          <button type="button" class="gcp-icon-btn" :aria-label="t('groupChat.panel.close')" @click="close">✕</button>
        </header>

        <div class="gcp-members">
          <button
            v-for="m in chat.members"
            :key="m.pane_id"
            type="button"
            class="gcp-chip"
            :class="{ off: !m.online, lead: m.pane_id === chat.commander_pane }"
            :title="m.mode === 'mention' ? t('groupChat.member.mention-only') : t('groupChat.member.focus')"
            @click="emit('focus-pane', m.pane_id)"
          >
            <span class="gcp-dot" :class="{ busy: m.busy, off: !m.online }" aria-hidden="true"></span>
            <span v-if="m.pane_id === chat.commander_pane" aria-hidden="true">🎙</span>
            <span v-truncate>{{ m.name || m.pane_id }}</span>
            <span v-if="m.mode === 'mention'" class="gcp-chip-mode">@</span>
          </button>
        </div>

        <section v-if="settingsOpen" class="gcp-settings" data-testid="group-chat-settings-panel">
          <div class="gcp-two">
            <label class="gcp-field">
              <span class="gcp-lb">{{ t('groupChat.settings.commander') }}</span>
              <select v-model="commanderChoice" data-testid="group-chat-settings-commander">
                <option value="">{{ t('groupChat.commander.none') }}</option>
                <option v-if="chat.commander_kind === 'commander'" :value="`commander:${chat.commander_ref}`">{{ commanderLabel }}</option>
                <option v-for="m in chat.members" :key="m.pane_id" :value="m.pane_id">{{ m.name || m.pane_id }}</option>
              </select>
            </label>
            <label class="gcp-field">
              <span class="gcp-lb">{{ t('groupChat.settings.budget') }}</span>
              <input v-model.number="budget" type="number" min="1000" step="1000" data-testid="group-chat-settings-budget" />
            </label>
          </div>
          <label class="gcp-field">
            <span class="gcp-lb">{{ t('groupChat.settings.offline') }}</span>
            <select v-model="policy" data-testid="group-chat-settings-offline">
              <option value="free">{{ t('groupChat.offline.free') }}</option>
              <option value="ask">{{ t('groupChat.offline.ask') }}</option>
            </select>
          </label>
          <div class="gcp-field">
            <span class="gcp-lb">{{ t('groupChat.settings.modes') }}</span>
            <ul class="gcp-modes">
              <li v-for="m in chat.members" :key="m.pane_id">
                <span v-truncate>{{ m.name || m.pane_id }}</span>
                <select :value="m.mode" :aria-label="m.name" @change="setMode(m.pane_id, ($event.target as HTMLSelectElement).value as GroupMemberMode)">
                  <option value="all">{{ t('groupChat.member.mode-all') }}</option>
                  <option value="mention">{{ t('groupChat.member.mode-mention') }}</option>
                </select>
                <span class="gcp-used">{{ t('groupChat.member.used', { tokens: m.used_tokens.toLocaleString() }) }}</span>
              </li>
            </ul>
          </div>
          <div class="gcp-actions">
            <button v-if="!confirmDelete" type="button" class="gcp-btn gcp-btn--danger" data-testid="group-chat-delete" @click="confirmDelete = true">{{ t('groupChat.settings.delete') }}</button>
            <template v-else>
              <span class="gcp-hint">{{ t('groupChat.settings.delete-confirm') }}</span>
              <button type="button" class="gcp-btn" @click="confirmDelete = false">{{ t('groupChat.settings.cancel') }}</button>
              <button type="button" class="gcp-btn gcp-btn--danger" data-testid="group-chat-delete-confirm" @click="removeChat">{{ t('groupChat.settings.delete') }}</button>
            </template>
            <span class="gcp-spacer"></span>
            <button type="button" class="gcp-btn gcp-btn--primary" :disabled="store.busy.value" data-testid="group-chat-settings-save" @click="saveSettings">{{ t('groupChat.settings.save') }}</button>
          </div>
        </section>

        <div v-if="chat.summary" class="gcp-summary">
          <span class="gcp-lb">{{ t('groupChat.thread.summary') }}</span>
          <p>{{ chat.summary }}</p>
        </div>

        <ol ref="threadEl" class="gcp-thread" data-testid="group-chat-thread">
          <li v-if="!store.thread.value.length" class="gcp-empty">{{ t('groupChat.thread.empty') }}</li>
          <li
            v-for="m in store.thread.value"
            :key="m.seq"
            class="gcp-msg"
            :class="[`kind-${m.kind}`, { mine: m.sender === USER_SENDER }]"
            :data-kind="m.kind"
          >
            <template v-if="m.kind === 'pass'">
              <span class="gcp-pass">{{ t('groupChat.thread.pass', { name: senderName(m) }) }}</span>
            </template>
            <template v-else-if="m.kind === 'system'">
              <span class="gcp-system">{{ m.text }}</span>
            </template>
            <template v-else-if="m.kind === 'summary'">
              <span class="gcp-system">{{ t('groupChat.thread.summary-updated', { name: senderName(m) }) }}</span>
            </template>
            <template v-else>
              <div class="gcp-msg-head">
                <span class="gcp-who">{{ senderName(m) }}</span>
                <span class="gcp-time">{{ time(m) }}</span>
              </div>
              <div class="gcp-body">{{ m.text }}</div>
            </template>
          </li>
        </ol>

        <p v-if="store.opError.value" class="gcp-err">{{ store.opError.value }}</p>
        <div class="gcp-composer">
          <ul v-if="mentionCandidates.length" class="gcp-mentions" role="listbox" data-testid="group-chat-mentions">
            <li
              v-for="(m, i) in mentionCandidates"
              :key="m.pane_id"
              role="option"
              :aria-selected="i === mentionIndex"
              :class="{ on: i === mentionIndex }"
              @mousedown.prevent="pickMention(m.name)"
            >@{{ m.name }}</li>
          </ul>
          <textarea
            ref="input"
            v-model="draft"
            rows="2"
            data-testid="group-chat-input"
            :placeholder="t('groupChat.composer.placeholder')"
            @keydown="onComposerKey"
          ></textarea>
          <button type="button" class="gcp-btn gcp-btn--primary" :disabled="!draft.trim() || store.busy.value" data-testid="group-chat-send" @click="send">{{ t('groupChat.composer.send') }}</button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.gcp-backdrop { position: fixed; inset: 0; z-index: calc(var(--z-modal) + 120); display: flex; align-items: center; justify-content: center; padding: 24px; background: var(--modal-backdrop); backdrop-filter: blur(var(--modal-backdrop-blur)); -webkit-backdrop-filter: blur(var(--modal-backdrop-blur)); -webkit-app-region: no-drag; }
.gcp { width: min(760px, 94vw); height: min(720px, calc(100vh - 48px)); display: flex; flex-direction: column; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg-elevated, var(--bg-secondary)); box-shadow: var(--shadow-modal); font-family: var(--font-ui); color: var(--text-primary); overflow: hidden; }
.gcp-hdr { display: flex; align-items: center; gap: 10px; padding: 10px 12px; border-bottom: 1px solid var(--border-muted); background: var(--bg-subtle); }
.gcp-hash { width: 28px; height: 28px; border-radius: var(--radius-md); display: inline-flex; align-items: center; justify-content: center; background: var(--accent-subtle); color: var(--accent-fg); font-weight: 700; flex-shrink: 0; }
.gcp-title { display: flex; flex-direction: column; min-width: 0; flex: 1; }
.gcp-name { font-size: var(--font-sm); font-weight: 600; color: var(--text-bright); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gcp-meta { font-size: var(--font-2xs); color: var(--text-muted); }
.gcp-warn { color: var(--attention-fg); }
.gcp-usage { display: flex; flex-direction: column; gap: 3px; width: 120px; flex-shrink: 0; }
.gcp-usage-label { font-size: var(--font-3xs); color: var(--text-muted); text-align: right; }
.gcp-usage-bar { height: 4px; border-radius: 2px; background: var(--bg-muted); overflow: hidden; }
.gcp-usage-fill { display: block; height: 100%; background: var(--accent-fg); }
.gcp-usage-fill.high { background: var(--attention-fg); }
.gcp-icon-btn { border: none; background: none; color: var(--text-muted); cursor: pointer; font-size: var(--font-sm); padding: 2px 4px; border-radius: var(--radius-sm); }
.gcp-icon-btn:hover, .gcp-icon-btn[aria-pressed="true"] { color: var(--text-bright); background: var(--bg-muted); }
.gcp-members { display: flex; flex-wrap: wrap; gap: 6px; padding: 8px 12px; border-bottom: 1px solid var(--border-muted); }
.gcp-chip { display: inline-flex; align-items: center; gap: 5px; max-width: 180px; padding: 2px 8px; border-radius: 999px; border: 1px solid var(--border-default); background: var(--bg-subtle); color: var(--text-primary); font-size: var(--font-2xs); cursor: pointer; }
.gcp-chip.lead { border-color: var(--accent-emphasis); }
.gcp-chip.off { opacity: 0.6; }
.gcp-chip-mode { color: var(--text-muted); }
.gcp-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--success-fg); flex-shrink: 0; }
.gcp-dot.busy { background: var(--accent-fg); }
.gcp-dot.off { background: var(--text-muted); }
.gcp-settings { display: flex; flex-direction: column; gap: 8px; padding: 10px 12px; border-bottom: 1px solid var(--border-muted); background: var(--bg-subtle); }
.gcp-two { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.gcp-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.gcp-lb { color: var(--text-muted); font-size: var(--font-3xs); }
.gcp-settings input, .gcp-settings select, .gcp-composer textarea { background: var(--bg-base); border: 1px solid var(--border-default); color: var(--text-bright); padding: 5px 8px; border-radius: 4px; font-family: inherit; font-size: var(--font-xs); box-sizing: border-box; width: 100%; }
.gcp-settings input:focus, .gcp-settings select:focus, .gcp-composer textarea:focus { outline: none; border-color: var(--accent-emphasis); }
.gcp-modes { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.gcp-modes li { display: grid; grid-template-columns: 1fr 140px auto; gap: 8px; align-items: center; font-size: var(--font-xs); }
.gcp-modes li > span:first-child { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gcp-used { color: var(--text-muted); font-size: var(--font-2xs); white-space: nowrap; }
.gcp-actions { display: flex; gap: 8px; align-items: center; }
.gcp-spacer { flex: 1; }
.gcp-hint { font-size: var(--font-2xs); color: var(--text-secondary); }
.gcp-summary { padding: 8px 12px; border-bottom: 1px solid var(--border-muted); background: var(--bg-subtle); }
.gcp-summary p { margin: 2px 0 0; font-size: var(--font-xs); color: var(--text-secondary); line-height: var(--lh-base); white-space: pre-wrap; }
.gcp-thread { list-style: none; margin: 0; padding: 10px 12px; flex: 1; min-height: 0; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.gcp-empty { color: var(--text-muted); font-size: var(--font-xs); text-align: center; padding: 24px 0; }
.gcp-msg { display: flex; flex-direction: column; gap: 2px; max-width: 88%; }
.gcp-msg.mine { align-self: flex-end; }
.gcp-msg.kind-pass, .gcp-msg.kind-system, .gcp-msg.kind-summary { align-self: center; max-width: 100%; }
.gcp-msg-head { display: flex; gap: 8px; align-items: baseline; }
.gcp-who { font-size: var(--font-2xs); font-weight: 600; color: var(--text-secondary); }
.gcp-time { font-size: var(--font-3xs); color: var(--text-muted); }
.gcp-body { padding: 7px 10px; border-radius: var(--radius-md); background: var(--bg-muted); color: var(--text-bright); font-size: var(--font-xs); line-height: var(--lh-base); white-space: pre-wrap; word-break: break-word; }
.gcp-msg.mine .gcp-body { background: var(--accent-subtle); }
.gcp-msg.kind-moderation .gcp-body, .gcp-msg.kind-conclusion .gcp-body { border: 1px solid var(--done-fg); background: color-mix(in srgb, var(--done-fg) 10%, transparent); }
.gcp-pass { font-size: var(--font-2xs); color: var(--text-muted); }
.gcp-system { font-size: var(--font-2xs); color: var(--text-secondary); padding: 2px 10px; border-radius: 999px; background: var(--bg-subtle); border: 1px solid var(--border-muted); }
.gcp-err { margin: 0; padding: 4px 12px; color: var(--danger-fg); font-size: var(--font-2xs); }
.gcp-composer { position: relative; display: flex; gap: 8px; align-items: flex-end; padding: 10px 12px; border-top: 1px solid var(--border-muted); }
.gcp-composer textarea { resize: none; flex: 1; }
.gcp-mentions { position: absolute; left: 12px; bottom: 100%; margin: 0 0 4px; padding: 4px; list-style: none; min-width: 180px; border: 1px solid var(--border-default); border-radius: var(--radius-md); background: var(--bg-elevated, var(--bg-secondary)); box-shadow: var(--shadow-modal); }
.gcp-mentions li { padding: 4px 8px; border-radius: var(--radius-sm); font-size: var(--font-xs); cursor: pointer; }
.gcp-mentions li.on, .gcp-mentions li:hover { background: var(--bg-muted); }
.gcp-btn { flex: none; border: 1px solid var(--border-default); background: var(--bg-muted); color: var(--text-bright); font-size: var(--font-xs); padding: 6px 16px; border-radius: 4px; cursor: pointer; }
.gcp-btn--primary { background: var(--success-emphasis); border-color: var(--success-strong); color: var(--text-on-emphasis); font-weight: 600; }
.gcp-btn--primary:not(:disabled):hover { background: var(--success-strong); }
.gcp-btn--danger { color: var(--danger-fg); }
.gcp-btn:disabled { opacity: 0.5; cursor: not-allowed; }
</style>
