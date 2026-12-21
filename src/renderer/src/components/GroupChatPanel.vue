<script setup lang="ts">
// A group chat's panel (0.2.52): the header (members, commander, this hour's
// usage), the thread (messages, PASS lines, system notices) and the user's
// composer with @-completion. The settings drawer changes the budget, the
// commander, what happens when the commander goes offline, each member's mode,
// and deletes the chat.
//
// The chat relays only: nothing here changes a member pane's permissions,
// account or mode — "mention" mode is which messages reach it, nothing more.
import { computed, inject, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { useGroupChats } from '../composables/useGroupChats'
import { useDialogFocus } from '../composables/useDialogFocus'
import { planSaveErrorText } from '../lib/planSaveError'
import GroupChatMessage from './GroupChatMessage.vue'
import PaneChannelButton from './PaneChannelButton.vue'
import { channelsKey } from '../composables/useChannels'
import LimitField from './LimitField.vue'
import type { PluginRegionContribution } from './PluginRegionHost.vue'
import { pluginCommands } from '../lib/pluginCommands'
import { usePluginInventory } from '../composables/usePluginInventory'
import {
  USER_SENDER,
  PLUGIN_SENDER,
  budgetRatio,
  budgetUsageTitle,
  GROUP_BUDGET_AUTO,
  GROUP_BUDGET_DEFAULT_NUMBER,
  completeMention,
  mentionQuery,
  type GroupMemberMode,
  type GroupMessage,
  type GroupOfflinePolicy,
  type GroupSegment,
} from '../lib/groupChat'

const props = defineProps<{
  /** The window's Navide plugin views: a moderating plugin's name when it has no command. */
  pluginContributions?: readonly PluginRegionContribution[]
}>()
const emit = defineEmits<{
  (e: 'focus-pane', paneId: string): void
  /** Show the view of the plugin moderating this chat. */
  (e: 'open-plugin', pluginId: string): void
}>()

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
// Chat channels, when the app provides them: the drawer connects this chat to one.
const channels = inject(channelsKey, null)
const channelBound = computed(() => !!chat.value && !!channels?.bindingForGroupChat(chat.value.id))
const open = computed(() => !!chat.value)
useDialogFocus(root, () => input.value)

const names = computed(() => new Map((chat.value?.members ?? []).map((m) => [m.pane_id, m.name])))

function senderName(m: GroupMessage): string {
  // A chat's sender ("telegram:alice") is named; the window's own messages are "you".
  if (m.sender === USER_SENDER) return m.sender_name || t('groupChat.thread.you')
  if (!m.sender) return t('groupChat.thread.system')
  // A Navide plugin always reads as one, whatever name it gives itself.
  if (m.sender.startsWith(PLUGIN_SENDER)) return t('groupChat.thread.plugin', { name: m.sender_name || m.sender.slice(PLUGIN_SENDER.length) })
  return m.sender_name || names.value.get(m.sender) || m.sender
}

// ── moderated segments ──
// The thread groups each segment's lines into one block, in the place the
// segment began: foldable, with its topic, order and conclusion card.
type ThreadItem =
  | { type: 'msg'; m: GroupMessage }
  | { type: 'seg'; seg: GroupSegment; lines: GroupMessage[]; conclusion: GroupMessage | null }

const items = computed<ThreadItem[]>(() => {
  const segs = new Map(store.segments.value.map((s) => [s.id, s]))
  const out: ThreadItem[] = []
  const blocks = new Map<string, Extract<ThreadItem, { type: 'seg' }>>()
  for (const m of store.thread.value) {
    const seg = m.segment_id ? segs.get(m.segment_id) : undefined
    if (!seg) {
      out.push({ type: 'msg', m })
      continue
    }
    let block = blocks.get(seg.id)
    if (!block) {
      block = { type: 'seg', seg, lines: [], conclusion: null }
      blocks.set(seg.id, block)
      out.push(block)
    }
    if (m.kind === 'conclusion') block.conclusion = m
    else block.lines.push(m)
  }
  return out
})

/** Folded segment blocks; an ended one starts folded (its conclusion stays visible). */
const unfolded = ref(new Set<string>())
const folded = (seg: GroupSegment): boolean => seg.state === 'ended' && !unfolded.value.has(seg.id)
function toggleSegment(id: string): void {
  const next = new Set(unfolded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  unfolded.value = next
}
function showSegment(id: string): void {
  unfolded.value = new Set([...unfolded.value, id])
  void nextTick(() => document.getElementById(`gcp-seg-${id}`)?.scrollIntoView({ block: 'start', behavior: 'smooth' }))
}

/** A speaker no longer in the member list keeps the name it last spoke under. */
const spokenNames = computed(() => new Map(store.thread.value.filter((m) => m.sender && m.sender_name).map((m) => [m.sender, m.sender_name])))
/** A speaker in a segment's order: a member, or the user. */
function speakerName(id: string): string {
  if (id === USER_SENDER) return t('groupChat.thread.you')
  return names.value.get(id) || spokenNames.value.get(id) || id
}
const orderNames = (seg: GroupSegment): string => seg.order.map(speakerName).join(' → ')
const segment = computed(() => (chat.value?.segment && chat.value.segment.state !== 'ended' ? chat.value.segment : null))
/** The open segment waits for the user's post or pass. */
const userTurn = computed(() => segment.value?.state === 'active' && segment.value.order[segment.value.turn] === USER_SENDER)
const segmentState = computed(() => {
  const seg = segment.value
  if (!seg) return ''
  if (seg.state === 'paused') return t('groupChat.segment.paused')
  if (seg.state === 'closing') return t('groupChat.segment.closing')
  if (userTurn.value) return t('groupChat.segment.your-turn')
  return t('groupChat.segment.turn', { name: names.value.get(seg.order[seg.turn] ?? '') || '—' })
})

/** The Navide plugin moderating the chat, '' when a pane or nobody does. */
const commanderPlugin = computed(() => {
  const c = chat.value
  return c?.commander_kind === 'plugin' ? c.commander_plugin || c.commander_ref : ''
})
const inventory = usePluginInventory()
/** A Navide plugin's name: its manifest's, else its commands', else its view's title, else its id. */
function pluginName(id: string): string {
  return inventory.installed.value.find((p) => p.id === id)?.displayName
    || pluginCommands.value.find((c) => c.pluginId === id)?.pluginName
    || props.pluginContributions?.find((c) => c.pluginId === id)?.title
    || id
}
const commanderPluginName = computed(() => (commanderPlugin.value ? pluginName(commanderPlugin.value) : ''))
/** The plugin the settings may name as commander: the one that created the chat (or moderates it now). */
const settingsPlugin = computed(() => chat.value?.owner_plugin || commanderPlugin.value)
// Read the installed list once a plugin not in it is named here; a failed read leaves the fallbacks.
watch(settingsPlugin, (id) => {
  if (id && !inventory.installed.value.some((p) => p.id === id)) inventory.refresh().catch(() => {})
}, { immediate: true })
/** The segment is done and only the moderating plugin, not open, can conclude it. */
const pluginAway = computed(() => !!commanderPlugin.value && !chat.value?.commander_online && segment.value?.state === 'closing')

async function passTurn(): Promise<void> {
  const c = chat.value
  if (c) await store.pass(c.id)
}

async function endSegment(): Promise<void> {
  const c = chat.value
  if (c) await store.endSegment(c.id)
}

// ── a member's private note ──
const brief = ref<{ paneId: string; text: string } | null>(null)
async function showBrief(paneId: string): Promise<void> {
  const c = chat.value
  if (!c) return
  brief.value = { paneId, text: '' }
  const text = await store.getBrief(c.id, paneId)
  if (brief.value?.paneId !== paneId) return
  if (text === null) brief.value = null
  else brief.value = { paneId, text }
}
watch(() => chat.value?.id, () => { brief.value = null })
const segmentPct = computed(() => {
  const seg = segment.value
  return seg && seg.budget_tokens ? Math.min(100, Math.round((seg.used_tokens / seg.budget_tokens) * 100)) : 0
})

async function askConverge(): Promise<void> {
  const c = chat.value
  if (c) await store.askConverge(c.id)
}

/** A refused "save as plan" in the user's words; other errors as the backend said them. */
const opErrorText = computed(() => {
  const code = store.planErrorCode.value
  return code ? planSaveErrorText(t, code, store.opError.value) : store.opError.value
})

const saved = ref<Record<string, string>>({})
const saving = ref('')
async function savePlan(seg: GroupSegment): Promise<void> {
  const c = chat.value
  if (!c || saving.value) return
  saving.value = seg.id
  try {
    const path = await store.saveConclusion(c.id, seg.id)
    if (path) saved.value = { ...saved.value, [seg.id]: path }
  } finally {
    saving.value = ''
  }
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
  brief.value = null
  store.close()
}

// Keep the newest message in view as the thread grows.
watch(() => store.thread.value.length, async () => {
  await nextTick()
  const el = threadEl.value
  if (el) el.scrollTop = el.scrollHeight
})

// ── settings ──
const budget = ref(GROUP_BUDGET_AUTO)
const policy = ref<GroupOfflinePolicy>('free')
const commanderChoice = ref('')
watch(() => [chat.value?.id, settingsOpen.value], () => {
  const c = chat.value
  if (!c) return
  budget.value = c.budget_per_hour
  policy.value = c.offline_policy
  commanderChoice.value = c.commander_kind === 'commander' ? `commander:${c.commander_ref}`
    : c.commander_kind === 'plugin' ? `plugin:${c.commander_ref}`
      : (c.commander_kind === 'pane' ? c.commander_ref : '')
}, { immediate: true })

async function saveSettings(): Promise<void> {
  const c = chat.value
  if (!c) return
  const changes: Record<string, unknown> = { budget_per_hour: Number(budget.value), offline_policy: policy.value }
  const choice = commanderChoice.value
  if (choice.startsWith('commander:')) {
    changes.commander_kind = 'commander'
    changes.commander_ref = choice.slice('commander:'.length)
  } else if (choice.startsWith('plugin:')) {
    changes.commander_kind = 'plugin'
    changes.commander_ref = choice.slice('plugin:'.length)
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
              · <span v-if="commanderPlugin" data-testid="group-chat-commander">{{ t('groupChat.panel.moderated-by', { name: commanderPluginName }) }}</span>
              <span v-else :class="{ 'gcp-warn': chat.commander_kind && !chat.commander_online }" data-testid="group-chat-commander">{{ t('groupChat.panel.commander', { name: commanderLabel }) }}</span>
              <template v-if="chat.quiet"> · {{ t('groupChat.quiet') }}</template>
            </span>
          </div>
          <div class="gcp-usage" :title="budgetUsageTitle(t, chat)" data-testid="group-chat-usage">
            <span class="gcp-usage-label">{{ t('groupChat.usage.label', { pct: usagePct }) }}</span>
            <span class="gcp-usage-bar"><span class="gcp-usage-fill" :class="{ high: usagePct >= 80 }" :style="{ width: usagePct + '%' }"></span></span>
          </div>
          <button type="button" class="gcp-icon-btn" :aria-pressed="settingsOpen" :title="t('groupChat.settings.title')" data-testid="group-chat-settings" @click="settingsOpen = !settingsOpen">⚙</button>
          <button type="button" class="gcp-icon-btn" :aria-label="t('groupChat.panel.close')" @click="close">✕</button>
        </header>

        <div class="gcp-members">
          <span v-for="m in chat.members" :key="m.pane_id" class="gcp-member">
            <button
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
            <button
              v-if="m.has_brief"
              type="button"
              class="gcp-brief-tag"
              :aria-expanded="brief?.paneId === m.pane_id"
              data-testid="group-chat-brief-tag"
              @click="showBrief(m.pane_id)"
            >{{ t('groupChat.member.brief') }}</button>
          </span>
          <div v-if="brief" class="gcp-brief" role="dialog" :aria-label="t('groupChat.member.brief')" data-testid="group-chat-brief">
            <span class="gcp-lb">{{ t('groupChat.member.brief') }}</span>
            <p>{{ brief.text }}</p>
            <div class="gcp-brief-actions">
              <button type="button" class="gcp-btn" data-testid="group-chat-brief-close" @click="brief = null">{{ t('groupChat.panel.close') }}</button>
            </div>
          </div>
        </div>

        <div v-if="segment && pluginAway" class="gcp-banner is-plugin-away" data-testid="group-chat-segment-banner">
          <span class="gcp-banner-icon" aria-hidden="true">🎙</span>
          <div class="gcp-banner-text">
            <span class="gcp-banner-topic" v-truncate>{{ t('groupChat.segment.plugin-offline') }}</span>
            <span class="gcp-banner-meta">{{ t('groupChat.segment.plugin-offline-hint') }}</span>
          </div>
          <button
            type="button"
            class="gcp-btn gcp-btn--primary"
            data-testid="group-chat-open-plugin"
            @click="emit('open-plugin', commanderPlugin)"
          >{{ t('groupChat.segment.open-plugin') }}</button>
          <button
            type="button"
            class="gcp-btn"
            :disabled="store.busy.value"
            data-testid="group-chat-end-segment"
            @click="endSegment"
          >{{ t('groupChat.segment.end') }}</button>
        </div>
        <div v-else-if="segment" class="gcp-banner" :class="`is-${segment.state}`" data-testid="group-chat-segment-banner">
          <span class="gcp-banner-icon" aria-hidden="true">🎙</span>
          <div class="gcp-banner-text">
            <span class="gcp-banner-topic" v-truncate>{{ t('groupChat.segment.banner', { topic: segment.topic }) }}</span>
            <span class="gcp-banner-meta">
              {{ segmentState }} · {{ segment.max_rounds ? t('groupChat.segment.round', { round: Math.min(segment.round, segment.max_rounds), max: segment.max_rounds }) : t('groupChat.segment.round-open', { round: segment.round }) }}
              · {{ t('groupChat.segment.usage', { pct: segmentPct }) }}
            </span>
          </div>
          <button
            v-if="userTurn"
            type="button"
            class="gcp-btn"
            :disabled="store.busy.value"
            data-testid="group-chat-pass"
            @click="passTurn"
          >{{ t('groupChat.segment.skip') }}</button>
          <button
            v-if="segment.state === 'active' && chat.commander_online"
            type="button"
            class="gcp-btn"
            :disabled="store.busy.value"
            data-testid="group-chat-converge"
            @click="askConverge"
          >{{ t('groupChat.segment.converge') }}</button>
        </div>
        <div v-if="store.segments.value.length" class="gcp-seglist" data-testid="group-chat-segments">
          <span class="gcp-lb">{{ t('groupChat.segment.list') }}</span>
          <button
            v-for="s in store.segments.value"
            :key="s.id"
            type="button"
            class="gcp-segchip"
            :class="`is-${s.state}`"
            @click="showSegment(s.id)"
          ><span v-truncate>{{ s.topic }}</span></button>
        </div>

        <section v-if="settingsOpen" class="gcp-settings" data-testid="group-chat-settings-panel">
          <div class="gcp-two">
            <label class="gcp-field">
              <span class="gcp-lb">{{ t('groupChat.settings.commander') }}</span>
              <select v-model="commanderChoice" data-testid="group-chat-settings-commander">
                <option value="">{{ t('groupChat.commander.none') }}</option>
                <option v-if="chat.commander_kind === 'commander'" :value="`commander:${chat.commander_ref}`">{{ commanderLabel }}</option>
                <option v-if="settingsPlugin" :value="`plugin:${settingsPlugin}`">{{ pluginName(settingsPlugin) }}</option>
                <option v-for="m in chat.members" :key="m.pane_id" :value="m.pane_id">{{ m.name || m.pane_id }}</option>
              </select>
            </label>
            <div class="gcp-field">
              <span class="gcp-lb">{{ t('groupChat.settings.budget') }}</span>
              <LimitField
                v-model="budget"
                :auto-value="GROUP_BUDGET_AUTO"
                :default-number="GROUP_BUDGET_DEFAULT_NUMBER"
                :min="1000"
                :step="1000"
                :label="t('groupChat.settings.budget')"
                testid="group-chat-settings-budget"
              />
            </div>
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
          <div v-if="channels" class="gcp-field" data-testid="group-chat-settings-channel">
            <span class="gcp-lb">{{ t('groupChat.settings.channel') }}</span>
            <div class="gcp-channel">
              <PaneChannelButton :pane-id="`groupchat:${chat.id}`" :pane-name="chat.name" :group-chat-id="chat.id" />
              <span v-if="!channelBound" class="gcp-hint">{{ t('groupChat.settings.channel-hint') }}</span>
            </div>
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
          <template v-for="item in items" :key="item.type === 'msg' ? `m${item.m.seq}` : `s${item.seg.id}`">
            <GroupChatMessage v-if="item.type === 'msg'" :message="item.m" :who="senderName(item.m)" />
            <li v-else :id="`gcp-seg-${item.seg.id}`" class="gcp-seg" :class="`is-${item.seg.state}`" data-testid="group-chat-segment">
              <button type="button" class="gcp-seg-head" :aria-expanded="!folded(item.seg)" @click="toggleSegment(item.seg.id)">
                <span aria-hidden="true">{{ folded(item.seg) ? '▸' : '▾' }} 🎙</span>
                <span class="gcp-seg-topic" v-truncate>{{ item.seg.topic }}</span>
                <span class="gcp-seg-meta">{{ t('groupChat.segment.lines', { count: item.lines.filter((l) => l.kind === 'message').length }) }}</span>
              </button>
              <p class="gcp-seg-order">{{ t('groupChat.segment.order', { names: orderNames(item.seg) }) }}</p>
              <ol v-if="!folded(item.seg)" class="gcp-seg-lines">
                <GroupChatMessage v-for="l in item.lines" :key="l.seq" :message="l" :who="senderName(l)" />
              </ol>
              <div v-if="item.conclusion" class="gcp-conclusion" data-testid="group-chat-conclusion">
                <span class="gcp-lb">{{ t('groupChat.segment.conclusion') }}</span>
                <p>{{ item.conclusion.text }}</p>
                <div class="gcp-conclusion-actions">
                  <span v-if="saved[item.seg.id]" class="gcp-hint" data-testid="group-chat-saved">{{ t('groupChat.segment.saved', { path: saved[item.seg.id] }) }}</span>
                  <button
                    v-else
                    type="button"
                    class="gcp-btn"
                    :disabled="saving === item.seg.id"
                    data-testid="group-chat-save-plan"
                    @click="savePlan(item.seg)"
                  >{{ t('groupChat.segment.save-plan') }}</button>
                </div>
              </div>
            </li>
          </template>
        </ol>

        <p v-if="store.opError.value" class="gcp-err" data-testid="group-chat-error">{{ opErrorText }}</p>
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
            :placeholder="userTurn ? t('groupChat.segment.your-turn') : t('groupChat.composer.placeholder')"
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
.gcp-members { position: relative; display: flex; flex-wrap: wrap; gap: 6px; padding: 8px 12px; border-bottom: 1px solid var(--border-muted); }
.gcp-member { display: inline-flex; min-width: 0; }
.gcp-member:has(.gcp-brief-tag) .gcp-chip { border-top-right-radius: 0; border-bottom-right-radius: 0; border-right: none; padding-right: 4px; }
.gcp-brief-tag { display: inline-flex; align-items: center; padding: 2px 8px 2px 4px; border-radius: 0 999px 999px 0; border: 1px solid var(--border-default); border-left: none; background: var(--bg-subtle); color: var(--accent-fg); font-size: var(--font-2xs); cursor: pointer; white-space: nowrap; }
.gcp-brief-tag:hover, .gcp-brief-tag[aria-expanded="true"] { background: var(--accent-subtle); }
.gcp-member:has(.lead) .gcp-brief-tag { border-color: var(--accent-emphasis); }
.gcp-brief { position: absolute; top: calc(100% - 2px); left: 12px; z-index: 2; width: min(340px, calc(100% - 24px)); display: flex; flex-direction: column; gap: 6px; padding: 10px 12px; border: 1px solid var(--border-default); border-radius: var(--radius-md); background: var(--bg-elevated, var(--bg-secondary)); box-shadow: var(--shadow-modal); }
.gcp-brief p { margin: 0; max-height: 200px; overflow-y: auto; font-size: var(--font-xs); color: var(--text-bright); line-height: var(--lh-base); white-space: pre-wrap; }
.gcp-brief-actions { display: flex; justify-content: flex-end; }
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
.gcp-channel { display: flex; align-items: center; gap: 8px; min-width: 0; }
/* The connect button takes its skin from where it sits (TerminalPane styles it in a pane header). */
.gcp-channel :deep(.pch-btn) { display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; width: 26px; height: 24px; padding: 0; color: var(--text-secondary); background: var(--bg-base); border: 1px solid var(--border-default); border-radius: 4px; cursor: pointer; }
.gcp-channel :deep(.pch-btn:hover) { color: var(--text-bright); border-color: var(--accent-emphasis); }
.gcp-channel :deep(.pch-btn .pch-icon) { width: 14px; height: 14px; }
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
.gcp-banner { display: flex; align-items: center; gap: 10px; padding: 8px 12px; border-bottom: 1px solid var(--border-muted); background: color-mix(in srgb, var(--done-fg) 8%, var(--bg-subtle)); }
.gcp-banner.is-paused, .gcp-banner.is-plugin-away { background: var(--attention-subtle); }
.gcp-banner-icon { font-size: var(--font-md); }
.gcp-banner-text { display: flex; flex-direction: column; min-width: 0; flex: 1; }
.gcp-banner-topic { font-size: var(--font-xs); font-weight: 600; color: var(--text-bright); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gcp-banner-meta { font-size: var(--font-2xs); color: var(--text-secondary); }
.gcp-seglist { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 6px 12px; border-bottom: 1px solid var(--border-muted); }
.gcp-segchip { max-width: 200px; display: inline-flex; padding: 1px 8px; border-radius: 999px; border: 1px solid var(--border-default); background: var(--bg-subtle); color: var(--text-primary); font-size: var(--font-2xs); cursor: pointer; }
.gcp-segchip > span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gcp-segchip.is-active, .gcp-segchip.is-closing { border-color: var(--done-fg); color: var(--done-fg); }
.gcp-seg { list-style: none; align-self: stretch; display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; border: 1px solid color-mix(in srgb, var(--done-fg) 45%, var(--border-muted)); border-radius: var(--radius-md); background: color-mix(in srgb, var(--done-fg) 5%, transparent); }
.gcp-seg-head { display: flex; align-items: center; gap: 8px; border: none; background: none; padding: 0; cursor: pointer; color: var(--text-bright); font-size: var(--font-xs); font-weight: 600; text-align: left; min-width: 0; }
.gcp-seg-topic { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gcp-seg-meta { font-size: var(--font-2xs); color: var(--text-muted); font-weight: 400; flex-shrink: 0; }
.gcp-seg-order { margin: 0; font-size: var(--font-2xs); color: var(--text-secondary); }
.gcp-seg-lines { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.gcp-conclusion { display: flex; flex-direction: column; gap: 4px; padding: 8px 10px; border-radius: var(--radius-md); border: 1px solid var(--done-fg); background: var(--bg-elevated, var(--bg-secondary)); }
.gcp-conclusion p { margin: 0; font-size: var(--font-xs); color: var(--text-bright); line-height: var(--lh-base); white-space: pre-wrap; }
.gcp-conclusion-actions { display: flex; justify-content: flex-end; }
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

<style>
/* The chat picker's popover is teleported to <body>: above this dialog while it is open. */
body:has(.gcp-backdrop) > .pch-pop { z-index: calc(var(--z-modal) + 130); }
</style>
