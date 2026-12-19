<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { isMacPlatform } from '@navide/plugin-ui/shared'
import type { useBackend } from '../../composables/useBackend'
import {
  DEFAULT_ACCOUNT,
  newAccountId,
  useChannels,
  type ChannelAccountState,
  type ChannelAgentRequest,
  type ChannelAllowEntry,
  type ChannelBinding,
  type ChannelLinkInvite,
  type ChannelManagedCreatedEvent,
  type ChannelOverviewChat,
  type ChannelPairingRequest,
  type ChannelPlatform,
} from '../../composables/useChannels'
import {
  CHANNEL_PLATFORM_SPECS,
  channelFieldLabel,
  channelPlatformLabel,
  clipboardTokenField,
  pluginChannelPlatforms,
  type PluginChannelPlatform,
  type RegisteredChannelPlatform,
} from '../../platform/channels'
import { channelBotLabel, channelBotTag } from '../../lib/channelIdentity'
import { relativeTime } from '../../lib/relativeTime'
import { channelBotSearchFields } from '../../lib/channelSearch'
import { channelsBotRequest, takeChannelsBotRequest, type ChannelsBotTarget } from '../../channelsBotRequest'
import ChannelLinkGuide from '../ChannelLinkGuide.vue'
import ChannelAccessRows from './ChannelAccessRows.vue'
import ChannelAgentRequests from './ChannelAgentRequests.vue'
import ChannelBotNav, { type ChannelNavGroup, type ChannelNavGroupAction, type ChannelNavGrouping, type ChannelNavItem, type ChannelNavSort } from './ChannelBotNav.vue'
import ChannelChatBindings from './ChannelChatBindings.vue'
import ChannelChatRateRow from './ChannelChatRateRow.vue'
import ChannelChatLanguageRow from './ChannelChatLanguageRow.vue'
import SettingsCard from './SettingsCard.vue'
import SettingRow from './SettingRow.vue'
import SettingsNotice from './SettingsNotice.vue'
import ToggleSwitch from './ToggleSwitch.vue'

/**
 * Settings → Channels: connect chat platforms, watch their connection state,
 * approve pairing requests and manage who may talk to panes. A platform can run
 * several bots, each with its own credential, connection and linked chats.
 * The left column lists the bots; the right one shows the picked bot whole: its
 * connection, pending requests, people and chats. Every bot stays mounted (only
 * shown or hidden), so a form, a link guide or ticked rows survive picking another.
 * Requests and senders whose bot does not exist here have a row of their own.
 * Secrets go to the backend once and are never shown again — a stored secret
 * only shows as masked. A new bot is added with "quick add": the backend keeps it
 * only once the platform accepted its credential, then the bot's link guide opens
 * the chat app with a fresh code. A Telegram bot in Bot Management Mode can also
 * create a new bot: Telegram opens a prefilled creation screen, and the bot it makes
 * arrives through the backend's quick add, then goes to its link guide the same way.
 * Under each bot are the chats it knows and the panes bound to each (from
 * channels.overview): jump to one, unbind one or several, clear orphans. The bot's
 * less used actions sit in its ⋯ menu.
 */
const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send' | 'on' | 'status'>
}>()

const { t, te, locale } = useI18n()
const store = useChannels(props.backend)

// Configured platforms first; otherwise the declared display order.
const specs = computed<RegisteredChannelPlatform[]>(() => {
  // Plugin platforms (0.2.53) come after the built-in ones.
  const visible = [...CHANNEL_PLATFORM_SPECS.filter((s) => !s.macOnly || isMacPlatform()), ...pluginChannelPlatforms()]
  return [
    ...visible.filter((s) => isConfigured(s.id)),
    ...visible.filter((s) => !isConfigured(s.id)),
  ]
})

/** A bot row: a configured bot, the not-yet-set-up default slot, or one being added. */
interface BotRow extends ChannelAccountState {
  key: string
  isNew: boolean
}

// What the right column shows: a bot's key, or one of these two views.
const ADD_VIEW = 'add'
const ORPHAN_VIEW = 'orphans'
// Null until the first load picks; a bot that goes away falls back to `defaultView`.
const picked = ref<string | null>(null)
// In a narrow window only one column shows: this one says the right column.
const detailOpen = ref(false)

// The bot being added, per platform: its form is open under the platform's bots.
const adding = reactive<Partial<Record<ChannelPlatform, string>>>({})
const expanded = ref<string | null>(null)
const busy = ref(false)
const errorByBot = reactive<Record<string, string>>({})
const drafts = reactive<Record<string, Record<string, string>>>({})
const listError = ref('')
// Rename and remove each ask on the row itself first.
const renaming = ref<string | null>(null)
const renameDraft = ref('')
const confirmingRemove = ref<string | null>(null)
// Quick add progress per bot; the invite it got is handed to the bot's link guide.
type QuickStep = 'verifying' | 'opening' | 'waiting' | 'done'
const quickStep = reactive<Record<string, QuickStep>>({})
const quickInvite = reactive<Record<string, ChannelLinkInvite>>({})
// Whether the link guide got the code command onto the clipboard.
const quickCopied = reactive<Record<string, boolean>>({})
// Added, but no invite reached the link guide: the row says to link from the guide.
const quickAdded = reactive<Record<string, boolean>>({})
// Added, but another program polls the same bot (409): shown until the bot connects.
const quickConflict = reactive<Record<string, boolean>>({})
const QUICK_STEPS: readonly QuickStep[] = ['verifying', 'opening', 'waiting', 'done']
// Creating a bot through a managing Telegram bot: the row asking for the disclosure to be
// confirmed, the request each manager row waits on, and why the last one failed.
const BOTFATHER_APP_URL = 'https://t.me/Botfather?startapp'
const managedAsk = ref<string | null>(null)
const managedWaiting = reactive<Record<string, string>>({})
const managedError = reactive<Record<string, string>>({})

function botKey(platform: string, account: string): string {
  return `${platform}:${account}`
}

function isConfigured(platform: ChannelPlatform): boolean {
  return !!store.platformState(platform)?.configured
}

function emptyBot(platform: ChannelPlatform, account: string, isNew: boolean): BotRow {
  return {
    key: botKey(platform, account), account, name: '', configured: false, enabled: false, isNew,
    status: { lifecycle: 'stopped', connected: false, reconnect_attempts: 0, last_error: '', last_connected_at: null, last_inbound_at: null, identity: '' },
    config: {}, capabilities: null,
  }
}

function botsOf(platform: ChannelPlatform): BotRow[] {
  const configured = store.platformState(platform)?.accounts ?? []
  const rows: BotRow[] = configured.map((a) => ({ ...a, key: botKey(platform, a.account), isNew: false }))
  if (!rows.length) rows.push(emptyBot(platform, DEFAULT_ACCOUNT, false))
  const added = adding[platform]
  if (added) rows.push(emptyBot(platform, added, true))
  return rows
}

function botLabel(bot: BotRow | ChannelAccountState): string {
  return channelBotLabel(bot, bot.account, t)
}

/** Names the bot of a pairing request or allowed sender that has none here. */
function entryBot(platform: ChannelPlatform, account: string | undefined): string {
  const bots = store.platformState(platform)?.accounts ?? []
  const id = account || DEFAULT_ACCOUNT
  return channelBotLabel(bots.find((b) => b.account === id), id, t)
}

function platformName(platform: string): string {
  return channelPlatformLabel(t, platform)
}

function statusText(bot: BotRow): string {
  if (!bot.configured) return t('channels.status.not-configured')
  if (!bot.enabled) return t('channels.status.disabled')
  const label = t(`channels.lifecycle.${bot.status.lifecycle}`)
  return bot.status.lifecycle === 'ready' && bot.status.identity ? `${label} ${bot.status.identity}` : label
}

/** A blocked bot's next automatic token check, or when a blocked bot came back. */
function authCheckText(bot: BotRow): string {
  if (!bot.configured || !bot.enabled) return ''
  const { lifecycle, next_auth_check_at: next, recovered_at: recovered } = bot.status
  const at = (ts: number): string => new Date(ts * 1000).toLocaleTimeString(locale.value, { hour: '2-digit', minute: '2-digit' })
  if (lifecycle === 'blocked' && next) return t('channels.bot.auth-recheck', { time: at(next) })
  if (lifecycle === 'ready' && recovered) return t('channels.bot.auth-recovered', { time: at(recovered) })
  return ''
}

function pendingCount(platform: ChannelPlatform): number {
  return store.pairing.value.filter((r) => r.platform === platform).length
}

/** The id of the Navide plugin that provides this platform; empty for a built-in one. */
function pluginOf(spec: RegisteredChannelPlatform): string {
  return 'plugin' in spec ? (spec as PluginChannelPlatform).plugin.pluginId : ''
}

/** The hosts a plugin platform's bot credential is sent to, as one list. */
function pluginHostsOf(spec: RegisteredChannelPlatform): string {
  return 'plugin' in spec ? (spec as PluginChannelPlatform).plugin.hosts.join(', ') : ''
}

function needsText(spec: RegisteredChannelPlatform): string {
  if (!spec.fields.length && spec.configNoteKey) return t(spec.configNoteKey)
  const fields = spec.fields.filter((f) => !f.optional).map((f) => channelFieldLabel(t, spec.id, f.key))
  return t('channels.needs', { fields: fields.join(' + ') })
}

function statusTone(bot: BotRow): string {
  if (!bot.configured || !bot.enabled) return 'muted'
  switch (bot.status.lifecycle) {
    case 'ready':
      return 'ok'
    case 'blocked':
      return 'bad'
    case 'recovering':
    case 'starting':
      return 'warn'
    default:
      return 'muted'
  }
}

function openForm(spec: RegisteredChannelPlatform, bot: BotRow): void {
  const draft: Record<string, string> = {}
  for (const f of spec.fields) {
    const v = f.secret ? '' : bot.config[f.key]
    draft[f.key] = typeof v === 'string' ? v : (f.options?.[0] ?? '')
  }
  if (bot.isNew) draft.name = ''
  drafts[bot.key] = draft
  errorByBot[bot.key] = ''
  expanded.value = bot.key
}

function toggleExpanded(spec: RegisteredChannelPlatform, bot: BotRow): void {
  if (expanded.value === bot.key) {
    expanded.value = null
    if (!bot.configured) show(ADD_VIEW)
    return
  }
  openForm(spec, bot)
  show(bot.key)
  if (usesQuickAdd(spec, bot)) void prefillFromClipboard(spec, bot.key)
}

function startAdding(spec: RegisteredChannelPlatform, readClipboard = true): string {
  const account = newAccountId()
  adding[spec.id] = account
  const bot = emptyBot(spec.id, account, true)
  openForm(spec, bot)
  show(bot.key)
  if (readClipboard && usesQuickAdd(spec, bot)) void prefillFromClipboard(spec, bot.key)
  return bot.key
}

// An add-a-bot form an agent opened (channels_bot_add_open / _fill), by the new bot's key:
// its request, if it filed one, and who asked. The clipboard is never read for these.
const agentAdd = reactive<Record<string, { requestId: string; requester: string }>>({})

function openAgentAdd(add: NonNullable<ChannelsBotTarget['add']>, platform: string): void {
  const spec = specs.value.find((s) => s.id === platform)
  if (!spec) return
  const key = startAdding(spec, false)
  if (add.name && drafts[key]) drafts[key].name = add.name
  agentAdd[key] = { requestId: add.requestId, requester: add.requester }
}

function fillAgentRequest(req: ChannelAgentRequest): void {
  openAgentAdd({
    name: req.draft.name ?? '',
    requestId: req.id,
    requester: req.requester.address || req.requester.pane_id || '',
  }, req.target.platform ?? '')
}

/** A bot not set up yet, on a platform with a credential to verify (not iMessage). */
function usesQuickAdd(spec: RegisteredChannelPlatform, bot: BotRow): boolean {
  return !bot.configured && spec.fields.some((f) => f.secret)
}

/** Read the clipboard only on a button press, and keep it only when it has the
 *  shape of one of the platform's empty credential fields; anything else is dropped unseen. */
async function prefillFromClipboard(spec: RegisteredChannelPlatform, key: string): Promise<void> {
  if (!spec.fields.some((f) => f.clipboardPattern)) return
  let text = ''
  try {
    text = await navigator.clipboard.readText()
  } catch {
    return
  }
  const field = clipboardTokenField(spec.fields, text)
  const draft = drafts[key]
  if (field && draft && !draft[field]) draft[field] = text.trim()
}

function closeForm(spec: RegisteredChannelPlatform, bot: BotRow): void {
  expanded.value = null
  if (bot.isNew) delete adding[spec.id]
}

/** Cancel on a form: a bot not set up yet has nothing else to show. */
function cancelForm(spec: RegisteredChannelPlatform, bot: BotRow): void {
  closeForm(spec, bot)
  if (!bot.configured) show(ADD_VIEW)
}

async function run(key: string | null, op: () => Promise<{ ok: boolean; error?: string }>): Promise<boolean> {
  busy.value = true
  try {
    const res = await op()
    const msg = res.ok ? '' : (res.error ?? t('channels.error.generic'))
    if (key) errorByBot[key] = msg
    else listError.value = msg
    return res.ok
  } finally {
    busy.value = false
  }
}

/** The form as a configure request; null (with the error shown) when a required field is empty. */
function formRequest(spec: RegisteredChannelPlatform, bot: BotRow): { config: Record<string, unknown>; secret: Record<string, string> | undefined } | null {
  const draft = drafts[bot.key] ?? {}
  const config: Record<string, unknown> = { ...bot.config }
  // The permission relay is always on (Navide Guard screens every chat approval).
  delete config.permission_relay
  delete config.secret_hint
  const secret: Record<string, string> = {}
  for (const f of spec.fields) {
    const v = (draft[f.key] ?? '').trim()
    if (f.secret) {
      if (v) secret[f.key] = v
    } else if (v || !f.optional) {
      config[f.key] = v
    } else {
      delete config[f.key]
    }
  }
  const name = (draft.name ?? '').trim()
  if (bot.isNew && name) config.name = name
  const missing = spec.fields.filter((f) =>
    f.optional ? false : f.secret ? !bot.configured && !secret[f.key] : !(config[f.key] as string)
  )
  if (missing.length) {
    errorByBot[bot.key] = t('channels.error.missing', { fields: missing.map((f) => channelFieldLabel(t, spec.id, f.key)).join(', ') })
    return null
  }
  // A platform without credentials (iMessage) still sends an empty secret.
  const sendSecret = Object.keys(secret).length > 0 || !spec.fields.some((f) => f.secret)
  return { config, secret: sendSecret ? secret : undefined }
}

async function save(spec: RegisteredChannelPlatform, bot: BotRow): Promise<void> {
  const req = formRequest(spec, bot)
  if (!req) return
  const ok = await run(bot.key, () => store.configure(spec.id, req.config, req.secret, bot.account))
  if (ok) closeForm(spec, bot)
}

async function quickAdd(spec: RegisteredChannelPlatform, bot: BotRow): Promise<void> {
  // Busy before the clipboard read: a second press meanwhile would add the same bot twice.
  if (busy.value) return
  busy.value = true
  try {
    if (spec.fields.some((f) => f.secret && !(drafts[bot.key]?.[f.key] ?? '').trim())) {
      await prefillFromClipboard(spec, bot.key)
    }
    const req = formRequest(spec, bot)
    if (!req) return
    // Only a platform whose primary link button opens a link gets an invite right away;
    // the others show their link guide once the bot is connected.
    const primary = spec.link.targets[0]
    const linkTarget = primary?.opensLink ? primary.target : undefined
    errorByBot[bot.key] = ''
    delete quickAdded[bot.key]
    delete quickConflict[bot.key]
    quickStep[bot.key] = 'verifying'
    const res = await store.quickAdd(spec.id, req.config, req.secret ?? {}, bot.account, linkTarget)
    if (!res.ok || !res.data) {
      delete quickStep[bot.key]
      const error = res.error ?? t('channels.error.generic')
      errorByBot[bot.key] = res.reason === 'rejected' || res.reason === 'network' || res.reason === 'timeout'
        ? t(`channels.quick.${res.reason}`, { platform: platformName(spec.id), error })
        : error
      return
    }
    if (res.data.warning === 'conflict') quickConflict[bot.key] = true
    closeForm(spec, bot)
    const agent = agentAdd[bot.key]
    if (agent) {
      delete agentAdd[bot.key]
      if (agent.requestId) void store.finishAgentRequest(agent.requestId, true, bot.account)
    }
    // The link guide only shows on a connected bot: hand it the invite only then.
    const added = botsOf(spec.id).find((b) => b.account === bot.account)
    if (res.data.link && added && isConnected(added)) {
      quickStep[bot.key] = 'opening'
      quickInvite[bot.key] = res.data.link
    } else {
      endQuickSteps(bot.key)
    }
  } finally {
    busy.value = false
  }
}

/** Stop the steps where the link guide cannot go on: the row says to link from the guide. */
function endQuickSteps(key: string): void {
  delete quickStep[key]
  delete quickInvite[key]
  quickAdded[key] = true
}

function quickOpened(key: string, copied: boolean): void {
  delete quickInvite[key]
  quickCopied[key] = copied
  if (quickStep[key] === 'opening') quickStep[key] = 'waiting'
}

function botLinked(key: string): void {
  delete quickAdded[key]
  if (quickStep[key]) quickStep[key] = 'done'
  loadOverview()
}

function stepState(key: string, step: QuickStep): string {
  const at = QUICK_STEPS.indexOf(quickStep[key] ?? 'verifying')
  const i = QUICK_STEPS.indexOf(step)
  return i === at ? 'current' : i < at ? 'past' : ''
}

function quickStepText(spec: RegisteredChannelPlatform, step: QuickStep): string {
  if (step === 'waiting') {
    return t(spec.link.urlCarriesCode ? 'channels.quick.step.waiting-start' : 'channels.quick.step.waiting-paste')
  }
  return t(`channels.quick.step.${step}`, { platform: platformName(spec.id) })
}

function openSetupLink(url: string): void {
  void window.agentTeam?.openExternal?.(url)
}

/** Make the t.me/newbot link (only after the disclosure was confirmed) and open it. */
async function createManaged(bot: BotRow): Promise<void> {
  if (busy.value) return
  managedAsk.value = null
  delete managedError[bot.key]
  busy.value = true
  try {
    const res = await store.managedCreate(bot.account)
    if (!res.ok || !res.data) {
      managedError[bot.key] = res.reason === 'manager_not_linked'
        ? t('channels.managed.manager-not-linked')
        : res.error ?? t('channels.error.generic')
      return
    }
    managedWaiting[bot.key] = res.data.request_id
    openSetupLink(res.data.url)
  } finally {
    busy.value = false
  }
}

function managedFailureText(ev: ChannelManagedCreatedEvent): string {
  // Only a request that ran out has no bot in Telegram; a quick add can time out too.
  if (ev.reason === 'timeout' && !ev.created) return t('channels.managed.timeout')
  if (ev.reason === 'token_unavailable') return t('channels.managed.token-unavailable')
  if (ev.reason === 'creator_not_linked') return t('channels.managed.creator-not-linked')
  const error = ev.error || t('channels.error.generic')
  const text = ev.reason === 'rejected' || ev.reason === 'network' || ev.reason === 'timeout'
    ? t(`channels.quick.${ev.reason}`, { platform: platformName('telegram'), error })
    : error
  // The bot exists in Telegram even though it was not added: a blind retry makes a second one.
  return ev.created ? `${text} ${t('channels.managed.created-note')}` : text
}

/** The created bot is added (or failed): hand its invite to its link guide, as quick add does. */
async function managedCreated(ev: ChannelManagedCreatedEvent): Promise<void> {
  const managerKey = Object.keys(managedWaiting).find((k) => managedWaiting[k] === ev.request_id)
  if (!managerKey) return
  delete managedWaiting[managerKey]
  if (!ev.ok || !ev.account) {
    managedError[managerKey] = managedFailureText(ev)
    return
  }
  await store.refresh()
  const key = botKey('telegram', ev.account)
  show(key)
  const added = botsOf('telegram').find((b) => b.account === ev.account)
  if (ev.link && added && isConnected(added)) {
    quickStep[key] = 'opening'
    quickInvite[key] = ev.link
  } else {
    endQuickSteps(key)
  }
}

watch(() => store.lastManagedCreated.value, (ev) => {
  if (ev) void managedCreated(ev)
})
// The backend keeps open requests in memory only: after a dropped connection none may be left.
watch(() => store.linkEpoch.value, () => {
  for (const key of Object.keys(managedWaiting)) delete managedWaiting[key]
})

/** Panes connected through this bot: removing it disconnects them. */
function boundCount(platform: ChannelPlatform, account: string): number {
  return store.bindings.value.filter((b) => b.platform === platform && (b.account || DEFAULT_ACCOUNT) === account).length
}

/** Group chats connected through this bot: removing it disconnects them too. */
function groupBindingsOf(platform: ChannelPlatform, account: string): ChannelBinding[] {
  return store.groupChatBindings.value.filter((b) => b.platform === platform && (b.account || DEFAULT_ACCOUNT) === account)
}

/** What removing a bot disconnects, panes and group chats alike. */
function removeAskText(platform: ChannelPlatform, account: string): string {
  const panes = boundCount(platform, account)
  const groups = groupBindingsOf(platform, account).length
  if (!groups) return t('channels.bot.remove-ask', { n: panes })
  if (!panes) return t('channels.bot.remove-ask-groups', { n: groups }, groups)
  return t('channels.bot.remove-ask-mixed', { panes, groups })
}

/** A group chat's own name, as the overview has it; the chat title when the overview has not loaded. */
function groupChatName(binding: ChannelBinding): string {
  for (const bot of store.overview.value) {
    for (const chat of bot.chats) {
      const hit = chat.bindings.find((b) => b.group_chat_id === binding.group_chat_id)
      if (hit) return hit.pane.name
    }
  }
  return binding.title
}

async function removeBot(spec: RegisteredChannelPlatform, bot: BotRow): Promise<void> {
  // The last bot takes the platform with it (allowlist and pairing requests too),
  // exactly as removing a platform always has.
  const last = (store.platformState(spec.id)?.accounts.length ?? 0) <= 1
  const ok = await run(bot.key, () => (last ? store.remove(spec.id) : store.remove(spec.id, bot.account)))
  confirmingRemove.value = null
  if (ok) expanded.value = null
}

function startRename(bot: BotRow): void {
  renaming.value = bot.key
  renameDraft.value = bot.name
}

async function saveRename(spec: RegisteredChannelPlatform, bot: BotRow): Promise<void> {
  const ok = await run(bot.key, () => store.renameAccount(spec.id, bot.account, renameDraft.value.trim()))
  if (ok) renaming.value = null
}

function isConnected(bot: BotRow): boolean {
  return bot.configured && bot.enabled && bot.status.connected && store.enabled.value
}

// The chats each bot knows and who is bound to each (channels.overview). A connected
// bot with none shows the linking guide as the next step; otherwise its chats.
const linkOpen = ref<string | null>(null)
const connectedBots = computed(() =>
  specs.value.flatMap((s) => botsOf(s.id).filter(isConnected).map((b) => ({ platform: s.id, bot: b })))
)
const connectedKey = computed(() => connectedBots.value.map((c) => c.bot.key).join(','))

function chatsOf(platform: ChannelPlatform, bot: BotRow): ChannelOverviewChat[] {
  return store.overviewFor(platform, bot.account)?.chats ?? []
}

function loadOverview(): void {
  void store.loadOverview()
}

// Pane names and states change without channels.changed: fetch afresh whenever the page shows.
onMounted(loadOverview)
onMounted(() => void store.loadShareOpenNotify())
onBeforeUnmount(() => store.releaseShareOpenNotify())
watch(() => [store.lastLinked.value, connectedKey.value], loadOverview)

// An invite waiting for the link guide, on a bot whose guide will not show
// (its chats failed to load, or it is no longer connected), must not hold the steps at "opening".
watch(
  () => Object.keys(quickStep).filter((k) => quickStep[k] === 'opening'
    && (!!store.overviewError.value || !connectedBots.value.some((c) => c.bot.key === k))),
  (stuck) => stuck.forEach(endQuickSteps)
)

/** "3 bots · 4 chats · 3 panes bound" for a configured platform. */
function platformSummary(platform: ChannelPlatform): string {
  const bots = store.platformState(platform)?.accounts.length ?? 0
  const known = store.overview.value.filter((b) => b.platform === platform)
  const chats = known.reduce((n, b) => n + b.chats.length, 0)
  const panes = known.reduce((n, b) => n + b.chats.reduce((m, c) => m + c.bindings.filter((x) => x.pane.exists).length, 0), 0)
  return t('channels.platform-summary', { bots, chats, panes })
}

// The ⋯ menu of one bot at a time; it closes on a pick, a click elsewhere, or Esc.
const menuOpen = ref<string | null>(null)

function closeMenu(e?: Event): void {
  if (e instanceof KeyboardEvent && e.key !== 'Escape') return
  if (e instanceof MouseEvent && (e.target as Element | null)?.closest?.('.ch-menu-wrap')) return
  menuOpen.value = null
}

onMounted(() => {
  document.addEventListener('mousedown', closeMenu)
  document.addEventListener('keydown', closeMenu)
})
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', closeMenu)
  document.removeEventListener('keydown', closeMenu)
})

function menuPick(action: () => void): void {
  menuOpen.value = null
  action()
}

function askRemove(spec: RegisteredChannelPlatform, bot: BotRow): void {
  if (expanded.value !== bot.key) openForm(spec, bot)
  confirmingRemove.value = bot.key
}

// Bot Management Mode: one hint per platform for the connected bots that lack it,
// until the user dismisses it on this machine.
const MANAGED_HINT_KEY = 'navide.channels.managedHintDismissed'
function readHintDismissed(): boolean {
  try {
    return localStorage.getItem(MANAGED_HINT_KEY) === '1'
  } catch {
    return false
  }
}
const managedHintDismissed = ref(readHintDismissed())

function dismissManagedHint(): void {
  managedHintDismissed.value = true
  try {
    localStorage.setItem(MANAGED_HINT_KEY, '1')
  } catch {
    // Not remembered: it hides for this session only.
  }
}

function botsWithoutManageMode(platform: ChannelPlatform): number {
  if (platform !== 'telegram') return 0
  return botsOf(platform).filter((b) => isConnected(b) && !b.status.can_manage_bots).length
}

function ownedBy(entry: { platform: string; account?: string }, platform: string, account: string): boolean {
  return entry.platform === platform && (entry.account || DEFAULT_ACCOUNT) === account
}

function pendingOf(platform: ChannelPlatform, bot: BotRow): ChannelPairingRequest[] {
  return store.pairing.value.filter((r) => ownedBy(r, platform, bot.account))
}

function allowedOf(platform: ChannelPlatform, bot: BotRow): ChannelAllowEntry[] {
  return store.allow.value.filter((e) => ownedBy(e, platform, bot.account))
}

// A request or sender is listed under its bot, so one whose bot is not set up here (or
// whose platform is not shown on this computer) would otherwise be out of reach.
const botKeys = computed(() => new Set(specs.value.flatMap((s) => botsOf(s.id).filter((b) => b.configured).map((b) => b.key))))
const hasBot = (entry: { platform: string; account?: string }) => botKeys.value.has(botKey(entry.platform, entry.account || DEFAULT_ACCOUNT))
const orphanRequests = computed(() => store.pairing.value.filter((r) => !hasBot(r)))
const orphanEntries = computed(() => store.allow.value.filter((e) => !hasBot(e)))
const hasOrphans = computed(() => orphanRequests.value.length + orphanEntries.value.length > 0)

/** Where a bot is bound ("workspace / pane", or how many) and when it was last active. */
function bindingText(platform: ChannelPlatform, bot: BotRow): string {
  const bindings = bot.bindings
  if (!bindings) return ''
  const groups = groupBindingsOf(platform, bot.account)
  let where: string
  if (!bindings.length && !groups.length) where = t('channels.bot.bound-none')
  else if (!bindings.length && groups.length === 1) where = t('channels.bot.bound-group', { name: groupChatName(groups[0]) })
  else if (!bindings.length) where = t('channels.bot.bound-groups', { n: groups.length })
  else if (groups.length) where = t('channels.bot.bound-mixed', { panes: bindings.length, groups: groups.length })
  else if (bindings.length === 1) where = [bindings[0].workspace_name, bindings[0].pane_name].filter(Boolean).join(' / ')
  else {
    const workspaces = [...new Set(bindings.map((b) => b.workspace_name).filter(Boolean))]
    where = t('channels.bot.bound-many', { n: bindings.length, workspaces: workspaces.join(', ') })
  }
  if (!bot.last_activity_at) return where
  const { unit, count } = relativeTime(bot.last_activity_at * 1000, Date.now())
  return `${where} · ${t(`time.ago-${unit}`, { count })}`
}

const BAD_TOKEN = /\b401\b|unauthori[sz]ed/i

/** Running / not linked / pane closed for a connected bot; token invalid / failed for a blocked one. */
function botFlag(platform: ChannelPlatform, bot: BotRow): ChannelNavItem['flag'] {
  if (!bot.configured || !bot.enabled) return undefined
  const { lifecycle, last_error: error } = bot.status
  if (lifecycle === 'blocked') {
    return BAD_TOKEN.test(error) ? { kind: 'bad', text: t('channels.bot.flag-token') } : { kind: 'bad', text: t('channels.bot.flag-failed') }
  }
  if (lifecycle !== 'ready' || !bot.bindings) return undefined
  // A group chat does not close the way a pane does: one bound keeps the bot running.
  if (!bot.bindings.length) {
    return groupBindingsOf(platform, bot.account).length
      ? { kind: 'ok', text: t('channels.bot.flag-running') }
      : { kind: 'off', text: t('channels.bot.flag-unbound') }
  }
  return bot.bindings.some((b) => b.pane_exists)
    ? { kind: 'ok', text: t('channels.bot.flag-running') }
    : { kind: 'warn', text: t('channels.bot.flag-pane-closed') }
}

function navItem(spec: RegisteredChannelPlatform, bot: BotRow): ChannelNavItem {
  const tone = statusTone(bot)
  const counts = t('channels.bot.summary', { people: allowedOf(spec.id, bot).length, chats: chatsOf(spec.id, bot).length })
  const status = bot.configured ? statusText(bot) : t('channels.status.not-configured')
  // The live handle names the bot; a stored name is only the user's label beside it.
  const name = bot.configured ? bot.status.identity || botLabel(bot) : bot.isNew ? t('channels.bot.new') : platformName(spec.id)
  return {
    key: bot.key,
    badge: spec.badge,
    name,
    tone,
    status,
    // Connected is the usual case: only the other states take room on the line.
    summary: !bot.configured ? status : tone === 'ok' ? counts : `${status} · ${counts}`,
    pending: pendingOf(spec.id, bot).length,
    ...(bot.configured ? {
      tag: channelBotTag(bot, name),
      ids: [bot.account, bot.bot_id ? `id ${bot.bot_id}` : ''].filter(Boolean).join(' · '),
      binding: bindingText(spec.id, bot),
      flag: botFlag(spec.id, bot),
      search: channelBotSearchFields(bot),
      botId: bot.bot_id ?? '',
    } : {}),
  }
}

/** A handful of bots is read at a glance; from this many on, the list gets a search box. */
const SEARCH_FROM = 6
const searchable = computed(() => navGroups.value.reduce((n, g) => n + g.items.length, 0) >= SEARCH_FROM)
const botNav = ref<InstanceType<typeof ChannelBotNav> | null>(null)

// "/" jumps to the search box from anywhere on the page but a text field.
function onPaneKey(e: KeyboardEvent): void {
  if (e.key !== '/' || !searchable.value || e.metaKey || e.ctrlKey || e.altKey) return
  const el = e.target as HTMLElement | null
  if (el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))) return
  e.preventDefault()
  botNav.value?.focusSearch()
}

// How the list is ordered and grouped, remembered on this machine.
const NAV_SORT_KEY = 'navide.channels.navSort'
const NAV_GROUP_KEY = 'navide.channels.navGroup'
function readPref<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const v = localStorage.getItem(key) as T | null
    return v && allowed.includes(v) ? v : fallback
  } catch {
    return fallback
  }
}
const navSort = ref<ChannelNavSort>(readPref(NAV_SORT_KEY, ['recent', 'name'] as const, 'recent'))
const navGrouping = ref<ChannelNavGrouping>(readPref(NAV_GROUP_KEY, ['none', 'workspace'] as const, 'none'))
watch(navSort, (v) => { try { localStorage.setItem(NAV_SORT_KEY, v) } catch { /* this session only */ } })
watch(navGrouping, (v) => { try { localStorage.setItem(NAV_GROUP_KEY, v) } catch { /* this session only */ } })

/** Most recently active first (never active last), or by name; a bot being added stays last. */
function sortBots(bots: BotRow[], items: Map<string, ChannelNavItem>): BotRow[] {
  const byRecent = (a: BotRow, b: BotRow) => (b.last_activity_at ?? 0) - (a.last_activity_at ?? 0)
  const byName = (a: BotRow, b: BotRow) => (items.get(a.key)?.name ?? '').localeCompare(items.get(b.key)?.name ?? '')
  const set = bots.filter((b) => !b.isNew)
  return [...set.sort(navSort.value === 'name' ? byName : byRecent), ...bots.filter((b) => b.isNew)]
}

/** The workspace a bot is listed under: that of its newest binding; '' when unbound. */
function botWorkspace(bot: BotRow): string {
  const newest = [...(bot.bindings ?? [])].sort((a, b) => b.created_at - a.created_at)[0]
  return newest ? newest.workspace_name || newest.workspace_path : ''
}

// Telegram's "Create a New Bot" on its group's header line, outside any one bot's card:
// shown while a switched-on bot reports Bot Management Mode (getMe's can_manage_bots),
// usable through the ones connected now. The card and ⋯ menu keep their own entries.
const managedAction = computed<ChannelNavGroupAction | undefined>(() => {
  if (!store.enabled.value) return undefined
  const spec = specs.value.find((s) => s.id === 'telegram')
  if (!spec) return undefined
  const holders = botsOf('telegram').filter((b) => b.configured && b.enabled && b.status.can_manage_bots === true)
  if (!holders.length) return undefined
  const ready = holders.filter((b) => isConnected(b) && !managedWaiting[b.key])
  // The row the user picked (not activeView, whose default is computed from navGroups).
  const chosen = ready.find((b) => b.key === picked.value)
  return {
    badge: spec.badge,
    label: t('channels.managed.create'),
    disabled: busy.value || !ready.length,
    note: holders.some((b) => isConnected(b)) ? '' : t('channels.managed.offline'),
    choices: (chosen ? [chosen] : ready).map((b) => ({
      key: b.key,
      label: t('channels.managed.create-via', { bot: b.status.identity || botLabel(b) }),
    })),
  }
})

// Through the bot picked: its card opens on the same confirmation its own button opens.
function runManagedAction(_group: string, key: string): void {
  show(key)
  managedAsk.value = key
}

const navGroups = computed<ChannelNavGroup[]>(() => {
  const groups = specs.value
    .map((spec) => ({
      spec,
      bots: botsOf(spec.id).filter((b) => b.configured || b.isNew || b.key === picked.value),
    }))
    .filter((g) => g.bots.length)
  const named = groups.length > 1
  const list: ChannelNavGroup[] = groups.flatMap(({ spec, bots }) => {
    const items = new Map(bots.map((b) => [b.key, navItem(spec, b)]))
    const sorted = sortBots(bots, items)
    const action = spec.id === 'telegram' ? managedAction.value : undefined
    // A group carrying an action keeps its platform name, even as the only platform.
    const platformLabel = named || action ? platformName(spec.id) : ''
    if (navGrouping.value !== 'workspace') {
      return [{ id: spec.id, label: platformLabel, items: sorted.map((b) => items.get(b.key)!), action }]
    }
    // Platform outside, workspace inside; the unbound ones last.
    const byWorkspace = new Map<string, BotRow[]>()
    for (const b of sorted) byWorkspace.set(botWorkspace(b), [...(byWorkspace.get(botWorkspace(b)) ?? []), b])
    const names = [...byWorkspace.keys()].filter(Boolean).sort((a, b) => a.localeCompare(b))
    if (byWorkspace.has('')) names.push('')
    return names.map((ws, i) => ({
      id: `${spec.id}:${ws}`,
      label: [platformLabel, ws || t('channels.bot.flag-unbound')].filter(Boolean).join(' · '),
      items: byWorkspace.get(ws)!.map((b) => items.get(b.key)!),
      action: i === 0 ? action : undefined,
    }))
  })
  if (hasOrphans.value) {
    list.push({
      id: ORPHAN_VIEW,
      label: '',
      items: [{
        key: ORPHAN_VIEW,
        badge: '?',
        name: t('channels.bot.orphans'),
        tone: '',
        status: '',
        summary: t('channels.bot.people', { n: orphanEntries.value.length }),
        pending: orphanRequests.value.length,
      }],
    })
  }
  return list
})

/** The first row with a request waiting, else the first row, else the platforms. */
const defaultView = computed(() => {
  const items = navGroups.value.flatMap((g) => g.items)
  return (items.find((i) => i.pending) ?? items[0])?.key ?? ADD_VIEW
})

function viewExists(key: string): boolean {
  if (key === ADD_VIEW) return true
  if (key === ORPHAN_VIEW) return hasOrphans.value
  return specs.value.some((s) => botsOf(s.id).some((b) => b.key === key))
}

const activeView = computed(() => (picked.value && viewExists(picked.value) ? picked.value : defaultView.value))
const narrowPane = computed(() => (detailOpen.value || !navGroups.value.length ? 'detail' : 'list'))

function show(key: string): void {
  picked.value = key
  detailOpen.value = true
}

// Once the page has data it stays on its row: a request arriving later only shows a count.
watch(() => store.loaded.value, (loaded) => {
  if (loaded && !picked.value && navGroups.value.length) picked.value = defaultView.value
}, { immediate: true })

// ui.settings.open {tab: "channels", platform, account}: show that bot once the page
// has data. A bot this page does not have is dropped and the page stays where it was.
watch(() => [channelsBotRequest.value, store.loaded.value] as const, ([request, loaded]) => {
  if (!request || !loaded) return
  takeChannelsBotRequest()
  if (request.add) {
    openAgentAdd(request.add, request.platform)
    return
  }
  const key = botKey(request.platform, request.account || DEFAULT_ACCOUNT)
  if (viewExists(key)) show(key)
}, { immediate: true })

function platformShown(spec: RegisteredChannelPlatform): boolean {
  return activeView.value === ADD_VIEW || activeView.value.startsWith(`${spec.id}:`)
}

/** The platform's own line: on the list of platforms, and above a bot not set up yet. */
function platformHeadShown(spec: RegisteredChannelPlatform): boolean {
  return activeView.value === ADD_VIEW || botsOf(spec.id).some((b) => !b.isNew && !b.configured && b.key === activeView.value)
}

function approve(req: ChannelPairingRequest): void {
  void run(null, () => store.approvePairing(req.platform, req.code))
}

function reject(req: ChannelPairingRequest): void {
  void run(null, () => store.rejectPairing(req.platform, req.code))
}

function removeEntry(entry: ChannelAllowEntry): void {
  void run(null, () => store.removeAllow(entry.platform, entry.sender_id, entry.account))
}
</script>

<template>
  <section class="channels-pane" data-settings-section="channels" @keydown="onPaneKey">
    <SettingsCard>
      <SettingRow :title="t('channels.global.title')" :description="t('channels.global.desc')">
        <template #control>
          <ToggleSwitch
            data-testid="channels-global-toggle"
            :model-value="store.enabled.value"
            :disabled="busy"
            :aria-label="t('channels.global.title')"
            @update:model-value="(v: boolean) => run(null, () => store.setGlobalEnabled(v))"
          />
        </template>
      </SettingRow>
      <SettingRow
        v-if="store.shareOpenNotify.value !== null"
        :title="t('channels.shareOpenNotify.title')"
        :description="t('channels.shareOpenNotify.desc')"
      >
        <template #control>
          <ToggleSwitch
            data-testid="channels-share-open-notify-toggle"
            :model-value="store.shareOpenNotify.value"
            :disabled="busy"
            :aria-label="t('channels.shareOpenNotify.title')"
            @update:model-value="(v: boolean) => run(null, () => store.setShareOpenNotify(v))"
          />
        </template>
      </SettingRow>
      <ChannelChatRateRow :backend="props.backend" />
      <ChannelChatLanguageRow :backend="props.backend" />
    </SettingsCard>
    <p v-if="listError || store.error.value" class="ch-error ch-list-error" role="alert">{{ listError || store.error.value }}</p>
    <ChannelAgentRequests :store="store" @fill="fillAgentRequest" />

    <div class="ch-layout" :class="{ 'ch-layout--solo': !navGroups.length }" :data-narrow-pane="narrowPane" data-testid="channel-layout">
      <ChannelBotNav
        v-if="navGroups.length"
        ref="botNav"
        class="ch-layout-nav"
        :groups="navGroups"
        v-model:sort="navSort"
        v-model:grouping="navGrouping"
        :searchable="searchable"
        :active="activeView"
        :add-active="activeView === ADD_VIEW"
        @select="show"
        @add="show(ADD_VIEW)"
        @action="runManagedAction"
      />
      <div class="ch-layout-detail" :class="{ 'ch-one': activeView !== ADD_VIEW }">
        <button
          v-if="navGroups.length"
          type="button"
          class="ch-back"
          data-testid="channel-nav-back"
          @click="detailOpen = false"
        >‹ {{ t('channels.bot.list') }}</button>
        <p v-if="activeView === ADD_VIEW" class="ch-section-hint" data-testid="channel-choose-platform">{{ t('channels.bot.choose-platform') }}</p>
      <SettingsCard>
        <div
          v-for="spec in specs"
          v-show="platformShown(spec)"
          :key="spec.id"
          class="ch-row"
          :data-platform="spec.id"
        >
          <div v-show="platformHeadShown(spec)" class="ch-row-head">
            <span class="ch-mark" :class="{ on: isConfigured(spec.id) }" aria-hidden="true">{{ spec.badge }}</span>
            <div class="ch-row-text">
              <div class="ch-row-title">
                <span class="ch-row-name">{{ platformName(spec.id) }}</span>
                <span
                  v-if="pendingCount(spec.id)"
                  class="ch-pill pending"
                  data-testid="channel-pending"
                >{{ t('channels.pending-count', { n: pendingCount(spec.id) }) }}</span>
              </div>
              <div class="ch-row-desc">{{ t(`channels.desc.${spec.id}`) }}</div>
              <div v-if="isConfigured(spec.id) && store.overviewLoaded.value" class="ch-row-summary" data-testid="channel-platform-summary">{{ platformSummary(spec.id) }}</div>
            </div>
            <!-- A platform with no bot yet: its status and Connect sit on the
                 platform's own line, right of the name and description. -->
            <div class="ch-row-actions">
              <template v-for="bot in botsOf(spec.id).filter((b) => !b.isNew && !b.configured)" :key="`head-${bot.key}`">
                <span class="ch-pill" :class="statusTone(bot)" data-testid="channel-status">{{ statusText(bot) }}</span>
                <button type="button" class="ch-btn ghost sm" data-testid="channel-manage" @click="toggleExpanded(spec, bot)">
                  {{ t('channels.connect') }}
                </button>
              </template>
              <button
                v-if="isConfigured(spec.id) && !adding[spec.id]"
                type="button"
                class="ch-btn ghost sm"
                :disabled="busy"
                data-testid="channel-add-bot"
                @click="startAdding(spec)"
              >{{ t('channels.bot.add') }}</button>
            </div>
          </div>

          <SettingsNotice
            v-if="botsWithoutManageMode(spec.id) && !managedHintDismissed"
            class="ch-platform-hint"
            tone="info"
            data-testid="channel-managed-enable"
            :message="t('channels.managed.enable-hint', { n: botsWithoutManageMode(spec.id) })"
          >
            <template #action>
              <a
                class="ch-setup-link"
                :href="BOTFATHER_APP_URL"
                data-testid="channel-managed-botfather"
                @click.prevent="openSetupLink(BOTFATHER_APP_URL)"
              >{{ t('channels.managed.open-botfather') }}</a>
              <button type="button" class="ch-link-btn" data-testid="channel-managed-dismiss" @click="dismissManagedHint">{{ t('channels.managed.dismiss') }}</button>
            </template>
          </SettingsNotice>

          <div
            v-for="bot in botsOf(spec.id)"
            v-show="activeView === bot.key"
            :key="bot.key"
            class="ch-bot"
            :class="{ 'ch-bot--bare': !bot.isNew && !bot.configured }"
            :data-account="bot.account"
            data-testid="channel-bot"
          >
            <div v-if="bot.isNew || bot.configured" class="ch-bot-head">
              <span class="ch-mark" :class="{ on: isConnected(bot) }" aria-hidden="true">{{ spec.badge }}</span>
              <div class="ch-row-text">
                <div class="ch-row-title">
                  <template v-if="bot.configured">
                    <form v-if="renaming === bot.key" class="ch-rename" @submit.prevent="saveRename(spec, bot)">
                      <input
                        v-model="renameDraft"
                        class="ch-input"
                        name="bot-name"
                        :placeholder="botLabel(bot)"
                        :aria-label="t('channels.bot.name')"
                        autocomplete="off"
                        spellcheck="false"
                      />
                      <button type="submit" class="ch-btn primary sm" :disabled="busy" data-testid="channel-rename-save">{{ t('channels.save') }}</button>
                      <button type="button" class="ch-btn ghost sm" :disabled="busy" @click="renaming = null">{{ t('channels.cancel') }}</button>
                    </form>
                    <span v-else class="ch-bot-name" data-testid="channel-bot-name">{{ botLabel(bot) }}</span>
                  </template>
                  <span v-else-if="bot.isNew" class="ch-bot-name">{{ t('channels.bot.new') }}</span>
                  <span v-if="bot.isNew || bot.configured" class="ch-pill" :class="statusTone(bot)" data-testid="channel-status">{{ statusText(bot) }}</span>
                </div>
                <div class="ch-row-desc">{{ platformName(spec.id) }}</div>
                <div
                  v-if="bot.status.last_error"
                  class="ch-row-error"
                  v-truncate
                  :class="statusTone(bot)"
                  data-testid="channel-last-error"
                >{{ bot.status.last_error }}</div>
                <div
                  v-if="authCheckText(bot)"
                  class="ch-row-desc"
                  data-testid="channel-auth-check"
                >{{ authCheckText(bot) }}</div>
                <div v-if="bot.plugin_hosts_pending" class="ch-row-desc" data-testid="channel-plugin-hosts-pending">
                  <span>{{ t('channels.plugin-hosts.changed', { hosts: bot.plugin_hosts_pending.join(', ') }) }}</span>
                  <button
                    type="button"
                    class="ch-btn sm"
                    :disabled="busy"
                    data-testid="channel-plugin-hosts-confirm"
                    @click="run(bot.key, () => store.confirmPluginHosts(spec.id, bot.account))"
                  >{{ t('channels.plugin-hosts.confirm') }}</button>
                </div>
              </div>
              <div class="ch-row-actions">
                <ToggleSwitch
                  v-if="bot.configured"
                  :model-value="bot.enabled"
                  :disabled="busy || !store.enabled.value"
                  :aria-label="t('channels.enable-platform', { platform: `${platformName(spec.id)} ${botLabel(bot)}` })"
                  @update:model-value="(v: boolean) => run(bot.key, () => store.setEnabled(spec.id, v, bot.account))"
                />
                <div v-if="bot.configured" class="ch-menu-wrap">
                  <button
                    type="button"
                    class="ch-btn ghost sm ch-menu-btn"
                    data-testid="channel-bot-menu"
                    aria-haspopup="menu"
                    :aria-expanded="menuOpen === bot.key"
                    :aria-label="t('channels.menu.label', { bot: botLabel(bot) })"
                    @click="menuOpen = menuOpen === bot.key ? null : bot.key"
                  >⋯</button>
                  <div v-show="menuOpen === bot.key" class="ch-menu" role="menu" data-testid="channel-bot-menu-list">
                    <button type="button" role="menuitem" :disabled="busy" data-testid="channel-rename" @click="menuPick(() => startRename(bot))">{{ t('channels.bot.rename') }}</button>
                    <button type="button" role="menuitem" data-testid="channel-manage" @click="menuPick(() => toggleExpanded(spec, bot))">{{ t('channels.menu.connection') }}</button>
                    <button
                      v-if="spec.id === 'telegram' && isConnected(bot) && !managedWaiting[bot.key]"
                      type="button"
                      role="menuitem"
                      :disabled="busy || !bot.status.can_manage_bots"
                      data-testid="channel-managed-create"
                      @click="menuPick(() => { managedAsk = bot.key })"
                    >{{ t('channels.managed.create') }}<small v-if="!bot.status.can_manage_bots" class="ch-menu-note">{{ t('channels.menu.create-off') }}</small></button>
                    <button
                      v-if="isConnected(bot)"
                      type="button"
                      role="menuitem"
                      data-testid="channel-link-account"
                      :aria-expanded="linkOpen === bot.key"
                      @click="menuPick(() => { linkOpen = linkOpen === bot.key ? null : bot.key })"
                    >{{ t('channels.link.link-account') }}</button>
                    <button type="button" role="menuitem" class="danger" :disabled="busy" data-testid="channel-remove-bot" @click="menuPick(() => askRemove(spec, bot))">{{ t('channels.menu.remove') }}</button>
                  </div>
                </div>
              </div>
            </div>

            <template v-if="quickStep[bot.key]">
              <ol class="ch-quick-steps" data-testid="channel-quick-steps" :data-step="quickStep[bot.key]">
                <li v-for="step in QUICK_STEPS" :key="step" :class="stepState(bot.key, step)">{{ quickStepText(spec, step) }}</li>
              </ol>
              <p
                v-if="quickStep[bot.key] === 'waiting' && !spec.link.urlCarriesCode && quickCopied[bot.key]"
                class="ch-form-hint"
                data-testid="channel-quick-copied"
              >{{ t('channels.quick.copied-code', { platform: platformName(spec.id) }) }}</p>
            </template>
            <p v-else-if="quickAdded[bot.key]" class="ch-form-hint" data-testid="channel-quick-added">{{ t('channels.quick.added') }}</p>
            <p v-if="quickConflict[bot.key] && !isConnected(bot)" class="ch-form-hint" data-testid="channel-quick-conflict">{{ t('channels.quick.conflict') }}</p>

            <div
              v-if="spec.id === 'telegram' && isConnected(bot) && (bot.status.can_manage_bots || managedWaiting[bot.key] || managedAsk === bot.key || managedError[bot.key])"
              class="ch-managed"
            >
              <p v-if="managedWaiting[bot.key]" class="ch-form-hint" data-testid="channel-managed-waiting">{{ t('channels.managed.waiting') }}</p>
              <template v-else-if="managedAsk === bot.key && bot.status.can_manage_bots">
                <p class="ch-managed-title" data-testid="channel-managed-title">{{ t('channels.managed.title', { manager: bot.status.identity }) }}</p>
                <SettingsNotice class="ch-managed-warn" tone="warning" role="note" data-testid="channel-managed-disclose" :message="t('channels.managed.disclose', { manager: bot.status.identity })" />
                <div class="ch-form-actions">
                  <button type="button" class="ch-btn ghost sm" data-testid="channel-managed-cancel" @click="managedAsk = null">{{ t('channels.cancel') }}</button>
                  <button type="button" class="ch-btn primary sm" :disabled="busy" data-testid="channel-managed-confirm" @click="createManaged(bot)">{{ t('channels.managed.confirm') }}</button>
                </div>
              </template>
              <!-- Kept in sight on a bot that can create bots; the ⋯ menu keeps its entry too. -->
              <button
                v-else-if="bot.status.can_manage_bots"
                type="button"
                class="ch-btn ghost sm"
                :disabled="busy"
                data-testid="channel-managed-start"
                @click="managedAsk = bot.key"
              >{{ t('channels.managed.create') }}</button>
              <p v-if="managedError[bot.key]" class="ch-error" role="alert" data-testid="channel-managed-error">{{ managedError[bot.key] }}</p>
            </div>

            <form v-if="expanded === bot.key" class="ch-form" @submit.prevent="usesQuickAdd(spec, bot) ? quickAdd(spec, bot) : save(spec, bot)">
              <div class="ch-form-notes">
                <p class="ch-form-needs" data-testid="channel-needs">{{ needsText(spec) }}</p>
                <template v-if="spec.setupLink && !bot.configured">
                  <a
                    class="ch-setup-link"
                    :href="spec.setupLink.url"
                    data-testid="channel-setup-link"
                    @click.prevent="openSetupLink(spec.setupLink.url)"
                  >{{ t(spec.setupLink.label) }}</a>
                  <p class="ch-form-hint">{{ t(spec.setupLink.hint) }}</p>
                </template>
                <p v-if="te(`channels.hint.${spec.id}`)" class="ch-form-hint" data-testid="channel-hint">{{ t(`channels.hint.${spec.id}`) }}</p>
                <p v-if="spec.singleReceiver" class="ch-form-hint" data-testid="channel-single-receiver">{{ t('channels.single-receiver-hint') }}</p>
                <p v-if="pluginOf(spec)" class="ch-form-hint" data-testid="channel-plugin-hint">{{ t('channels.plugin-hint', { plugin: pluginOf(spec), hosts: pluginHostsOf(spec) }) }}</p>
              </div>
              <label v-if="bot.isNew && !usesQuickAdd(spec, bot)" class="ch-field">
                <span class="ch-field-label">{{ t('channels.bot.name') }} {{ t('channels.optional') }}</span>
                <input v-model="drafts[bot.key]!.name" class="ch-input" name="name" autocomplete="off" spellcheck="false" />
              </label>
              <label v-for="f in spec.fields" :key="f.key" class="ch-field">
                <span class="ch-field-label">{{ channelFieldLabel(t, spec.id, f.key) }}<template v-if="f.optional"> {{ t('channels.optional') }}</template></span>
                <select v-if="f.options" v-model="drafts[bot.key]![f.key]" class="ch-input" :name="f.key">
                  <option v-for="o in f.options" :key="o" :value="o">{{ t(`channels.option.${o}`) }}</option>
                </select>
                <input
                  v-else
                  v-model="drafts[bot.key]![f.key]"
                  class="ch-input"
                  :type="f.secret ? 'password' : 'text'"
                  :name="f.key"
                  autocomplete="off"
                  spellcheck="false"
                  :placeholder="f.secret && bot.configured ? t('channels.secret-stored') : ''"
                />
              </label>
              <p v-if="agentAdd[bot.key]" class="ch-form-hint" data-testid="channel-agent-add-note">
                {{ t('channels.agent.add-note', { requester: agentAdd[bot.key]!.requester || '?' }) }}
              </p>
              <details v-if="bot.isNew && usesQuickAdd(spec, bot)" class="ch-advanced" data-testid="channel-advanced" :open="!!agentAdd[bot.key]">
                <summary>{{ t('channels.quick.advanced') }}</summary>
                <label class="ch-field">
                  <span class="ch-field-label">{{ t('channels.bot.name') }} {{ t('channels.optional') }}</span>
                  <input v-model="drafts[bot.key]!.name" class="ch-input" name="name" autocomplete="off" spellcheck="false" />
                </label>
              </details>
              <p v-if="errorByBot[bot.key]" class="ch-error" role="alert">{{ errorByBot[bot.key] }}</p>
              <p v-if="confirmingRemove === bot.key" class="ch-form-hint ch-remove-ask" data-testid="channel-remove-ask">
                {{ removeAskText(spec.id, bot.account) }}
              </p>
              <div class="ch-form-actions">
                <template v-if="bot.configured">
                  <button
                    v-if="confirmingRemove !== bot.key"
                    type="button"
                    class="ch-btn danger-ghost sm"
                    :disabled="busy"
                    data-testid="channel-remove"
                    @click="confirmingRemove = bot.key"
                  >{{ t('channels.remove') }}</button>
                  <template v-else>
                    <button type="button" class="ch-btn ghost sm" :disabled="busy" data-testid="channel-remove-cancel" @click="confirmingRemove = null">{{ t('channels.cancel') }}</button>
                    <button type="button" class="ch-btn danger-ghost sm" :disabled="busy" data-testid="channel-remove-confirm" @click="removeBot(spec, bot)">{{ t('channels.remove') }}</button>
                  </template>
                </template>
                <span class="ch-spacer"></span>
                <button type="button" class="ch-btn ghost sm" :disabled="busy" @click="cancelForm(spec, bot)">{{ t('channels.cancel') }}</button>
                <button v-if="usesQuickAdd(spec, bot)" type="submit" class="ch-btn primary sm" :disabled="busy" data-testid="channel-quick-add">
                  {{ quickStep[bot.key] === 'verifying' ? t('channels.quick.verifying') : t('channels.quick.add') }}
                </button>
                <button v-else type="submit" class="ch-btn primary sm" :disabled="busy" data-testid="channel-save">{{ t('channels.save') }}</button>
              </div>
            </form>

            <template v-if="bot.configured">
              <div v-if="pendingOf(spec.id, bot).length" class="ch-block" data-testid="channel-bot-pending">
                <div class="ch-block-label">{{ t('channels.bot.section-pending') }}</div>
                <p class="ch-section-hint">{{ t('channels.pairing.hint') }}</p>
                <ChannelAccessRows :requests="pendingOf(spec.id, bot)" :busy="busy" @approve="approve" @reject="reject" />
              </div>
              <div class="ch-block" data-testid="channel-bot-people">
                <div class="ch-block-label">{{ t('channels.bot.section-people') }}</div>
                <ChannelAccessRows v-if="allowedOf(spec.id, bot).length" :entries="allowedOf(spec.id, bot)" :busy="busy" @remove="removeEntry" />
                <p v-else class="ch-section-hint" data-testid="allow-empty">{{ t('channels.allow.empty') }}</p>
              </div>
            </template>
            <div v-if="bot.configured || chatsOf(spec.id, bot).length" class="ch-block" data-testid="channel-bot-chats">
              <div class="ch-block-label">{{ t('channels.bot.section-chats') }}</div>
              <div v-if="isConnected(bot) && store.overviewError.value" class="ch-link" data-testid="channel-link-block">
                <div class="ch-link-summary">
                  <span class="ch-link-error" role="alert">{{ t('channels.link.count-failed', { error: store.overviewError.value }) }}</span>
                  <button type="button" class="ch-btn ghost sm" data-testid="channel-link-retry" @click="loadOverview">{{ t('action.retry') }}</button>
                </div>
              </div>
              <div
                v-else-if="isConnected(bot) && store.overviewLoaded.value
                  && (!chatsOf(spec.id, bot).length || (quickStep[bot.key] && quickStep[bot.key] !== 'done'))"
                class="ch-link next"
                data-testid="channel-link-block"
              >
                <div class="ch-link-title" data-testid="channel-next-step">{{ t('channels.link.next-step') }}</div>
                <p class="ch-link-desc">{{ t('channels.link.next-step-desc', { platform: platformName(spec.id) }) }}</p>
                <ChannelLinkGuide
                  :store="store"
                  :platform="spec.id"
                  :account="bot.account"
                  :initial-invite="quickInvite[bot.key] ?? null"
                hide-pending
                  @opened="(copied) => quickOpened(bot.key, copied)"
                  @linked="botLinked(bot.key)"
                />
              </div>
              <div v-else-if="chatsOf(spec.id, bot).length" class="ch-link" data-testid="channel-link-block">
                <ChannelChatBindings :store="store" :chats="chatsOf(spec.id, bot)" :busy="busy" />
                <ChannelLinkGuide v-if="linkOpen === bot.key && isConnected(bot)" :store="store" :platform="spec.id" :account="bot.account" hide-pending @linked="loadOverview" />
              </div>
              <p
                v-if="!isConnected(bot) && !chatsOf(spec.id, bot).length"
                class="ch-section-hint"
                data-testid="channel-chats-empty"
              >{{ t('channels.bot.chats-empty') }}</p>
            </div>
          </div>
        </div>
        <div v-if="hasOrphans" v-show="activeView === ORPHAN_VIEW" class="ch-orphans" data-testid="channel-orphans">
          <div class="ch-bot-head">
            <span class="ch-mark" aria-hidden="true">?</span>
            <div class="ch-row-text">
              <span class="ch-bot-name">{{ t('channels.bot.orphans') }}</span>
              <div class="ch-row-desc">{{ t('channels.bot.orphans-hint') }}</div>
            </div>
          </div>
          <div class="ch-block">
            <ChannelAccessRows
              :requests="orphanRequests"
              :entries="orphanEntries"
              :busy="busy"
              :where-of="entryBot"
              @approve="approve"
              @reject="reject"
              @remove="removeEntry"
            />
          </div>
        </div>
      </SettingsCard>
      </div>
    </div>

  </section>
</template>

<style scoped>
.channels-pane { display: flex; flex-direction: column; container: channels-pane / inline-size; }

/* Bots on the left, the picked one on the right. */
.ch-layout {
  display: grid;
  grid-template-columns: minmax(220px, 290px) minmax(0, 1fr);
  gap: 12px;
  align-items: start;
  margin-top: var(--space-group);
}
/* No bot yet: nothing to list, the platforms take the width. */
.ch-layout--solo { grid-template-columns: minmax(0, 1fr); }
.ch-layout-nav { position: sticky; top: 0; max-height: max(280px, calc(100vh - 300px)); }
.ch-layout-detail { min-width: 0; display: flex; flex-direction: column; }
/* The ⋯ menu may be taller than a short bot. */
.ch-layout-detail :deep(.settings-card) { overflow: visible; }
/* One bot shows at a time: the card's dividers between platforms have nothing to divide. */
.ch-layout-detail.ch-one :deep(.settings-card > *) { border-top: none; }
.ch-back { display: none; }
/* Too narrow for two columns: the list, or the picked bot with a way back. */
@container channels-pane (max-width: 600px) {
  .ch-layout { grid-template-columns: minmax(0, 1fr); }
  .ch-layout-nav { position: static; max-height: none; }
  .ch-layout[data-narrow-pane='list'] .ch-layout-detail { display: none; }
  .ch-layout[data-narrow-pane='detail'] .ch-layout-nav { display: none; }
  .ch-back {
    display: inline-flex;
    align-self: flex-start;
    align-items: center;
    min-height: var(--control-h-md);
    margin-bottom: 6px;
    padding: 0 4px;
    border: none;
    background: transparent;
    color: var(--accent-fg);
    font: inherit;
    font-size: var(--font-xs);
    cursor: pointer;
  }
}
.ch-list-error { margin-top: 8px; }
.ch-error { margin: 0; font-size: var(--font-2xs); color: var(--danger-fg); overflow-wrap: anywhere; }

/* Platform rows: same inset and type scale as SettingRow. */
.ch-row-head { display: flex; align-items: center; gap: 12px; padding: var(--space-row-y) var(--space-row-x); }
.ch-mark {
  flex-shrink: 0;
  width: 28px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-default);
  background: var(--bg-muted);
  color: var(--text-secondary);
  font-size: var(--font-2xs);
  font-weight: 700;
  letter-spacing: 0.02em;
}
.ch-mark.on { color: var(--accent-fg); border-color: var(--accent-muted); background: var(--accent-subtle); }
.ch-mark.sm { width: 22px; height: 22px; }
.ch-row-text { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.ch-row-title { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.ch-row-name { font-size: var(--font-row-title); font-weight: 600; color: var(--text-bright); }
.ch-row-desc { font-size: var(--font-row-desc); color: var(--text-secondary); }
.ch-row-summary { font-size: var(--font-2xs); color: var(--text-muted); }
/* The managed-bots hint is SettingsNotice. */
.ch-platform-hint { margin: var(--space-row-y) var(--space-row-x) 0; }
.ch-platform-hint .ch-setup-link { align-self: auto; }

/* A bot's ⋯ menu: the actions used less often than its switch. */
.ch-menu-wrap { position: relative; }
.ch-menu-btn { min-width: 28px; font-weight: 700; letter-spacing: 0.08em; }
.ch-menu {
  position: absolute;
  right: 0;
  top: calc(100% + 4px);
  z-index: 20;
  min-width: 220px;
  display: flex;
  flex-direction: column;
  padding: 4px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-overlay, var(--bg-base));
  box-shadow: var(--shadow-popover);
}
.ch-menu > button {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 1px;
  font: inherit;
  font-size: var(--font-xs);
  text-align: left;
  color: var(--text-primary);
  background: transparent;
  border: none;
  border-radius: 4px;
  padding: 6px 8px;
  cursor: pointer;
}
.ch-menu > button:hover:not(:disabled) { background: var(--bg-muted); }
.ch-menu > button:disabled { opacity: 0.55; cursor: not-allowed; }
.ch-menu > button.danger { color: var(--danger-fg); }
.ch-menu-note { font-size: var(--font-2xs); color: var(--text-secondary); }
.ch-row-error {
  font-size: var(--font-row-desc);
  color: var(--text-secondary);
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow-wrap: anywhere;
}
.ch-row-error.warn { color: var(--attention-fg); }
.ch-row-error.bad { color: var(--danger-fg); }
.ch-row-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }

/* The picked bot: its line, then one block each for requests, people and chats. */
.ch-bot, .ch-orphans { padding: var(--space-row-y) var(--space-row-x); }
/* A bot not set up yet has no line of its own (its status and Connect are on
   the platform line); only its connection form, once opened, shows here. */
.ch-bot--bare { padding-top: 0; }
.ch-block { margin: 12px calc(-1 * var(--space-row-x)) 0; padding: 12px var(--space-row-x) 0; border-top: 1px solid var(--border-muted); }
.ch-block-label {
  margin-bottom: 6px;
  font-size: var(--font-2xs);
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--text-secondary);
}
.ch-bot-head { display: flex; align-items: center; gap: 12px; }
.ch-bot-name { font-size: var(--font-row-title); font-weight: 600; color: var(--text-bright); }
.ch-link-btn { font: inherit; font-size: var(--font-2xs); color: var(--accent-fg); background: transparent; border: none; padding: 0; cursor: pointer; }
.ch-link-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.ch-rename { display: flex; align-items: center; gap: 6px; }
.ch-remove-ask { color: var(--danger-fg); }

/* Status pill: same shape as the account badges on the Accounts page. */
/* As tall as the Connect button beside it (28px), so the two read as one row. */
.ch-pill {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  box-sizing: border-box;
  min-height: var(--control-h-md);
  font-size: var(--font-xs);
  font-weight: 600;
  border-radius: 999px;
  padding: 0 10px;
  color: var(--text-secondary);
  background: var(--bg-muted);
  border: 1px solid var(--border-default);
  white-space: nowrap;
}
.ch-pill.ok { color: var(--success-fg); background: var(--success-subtle); border-color: var(--success-muted); }
.ch-pill.warn { color: var(--attention-on-subtle); background: var(--attention-subtle); border-color: var(--attention-muted); }
.ch-pill.bad { color: var(--danger-fg); background: var(--danger-subtle); border-color: var(--danger-muted); }
.ch-pill.pending { color: var(--accent-fg); background: var(--accent-subtle); border-color: var(--accent-muted); }

/* Connect / manage form, revealed under its row. */
.ch-form { display: flex; flex-direction: column; gap: 10px; margin: 12px 0 2px; }
.ch-form-notes { display: flex; flex-direction: column; gap: 4px; }
.ch-form-needs { margin: 0; font-size: var(--font-row-desc); font-weight: 600; color: var(--text-primary); }
.ch-form-hint { margin: 0; font-size: var(--font-row-desc); color: var(--text-secondary); line-height: 1.4; }
.ch-field { display: flex; flex-direction: column; gap: 4px; }
.ch-field-label { font-size: var(--font-2xs); color: var(--text-secondary); }
.ch-input {
  background: var(--bg-base);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  color: var(--text-primary);
  font-size: var(--font-xs);
  padding: 5px 8px;
}
.ch-input:hover { border-color: var(--border-strong); }
.ch-input:focus { border-color: var(--accent-focus); }
.ch-input:focus:not(:focus-visible) { outline: none; }
.ch-form-actions { display: flex; align-items: center; gap: 8px; }
.ch-setup-link { align-self: flex-start; font-size: var(--font-row-desc); color: var(--accent-fg); }
.ch-advanced > summary { cursor: pointer; font-size: var(--font-2xs); color: var(--text-secondary); }
.ch-advanced > .ch-field { margin-top: 6px; }

/* Quick add progress: verifying → opening → waiting → done. */
.ch-quick-steps { display: flex; flex-wrap: wrap; gap: 4px 14px; margin: 8px 0 0; padding: 0; list-style: none; font-size: var(--font-2xs); color: var(--text-secondary); }
.ch-quick-steps li.past { color: var(--success-fg); }
.ch-quick-steps li.current { color: var(--text-bright); font-weight: 600; }
.ch-spacer { flex: 1; }

/* Creating a bot through a managing Telegram bot. */
.ch-managed { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; margin: 8px 0 0; }
.ch-managed-title { margin: 0; font-size: var(--font-xs); font-weight: 600; color: var(--text-primary); }
.ch-managed-warn { margin: 0; }

/* Buttons: the Accounts page's button set. */
.ch-btn {
  border-radius: 5px;
  font-size: var(--font-xs);
  padding: 5px 10px;
  cursor: pointer;
  border: 1px solid var(--border-default);
  background: transparent;
  color: var(--text-primary);
  white-space: nowrap;
}
/* Small in type, not in reach: Connect and the row actions keep a 28px target. */
.ch-btn.sm { display: inline-flex; align-items: center; justify-content: center; box-sizing: border-box; min-height: var(--control-h-md); font-size: var(--font-xs); padding: 0 10px; }
.ch-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.ch-btn.primary { background: var(--accent-emphasis); border-color: var(--accent-emphasis); color: var(--text-on-emphasis); }
.ch-btn.primary:hover:not(:disabled) { background: var(--accent-fg); border-color: var(--accent-fg); }
.ch-btn.ghost { color: var(--text-secondary); }
.ch-btn.ghost:hover:not(:disabled) { border-color: var(--border-strong); color: var(--text-primary); }
.ch-btn.danger-ghost { color: var(--danger-fg); border-color: var(--danger-muted); }
.ch-btn.danger-ghost:hover:not(:disabled) { border-color: var(--danger-fg); }

/* Linking guide under a connected platform, aligned with the row text. */
.ch-link { display: flex; flex-direction: column; gap: 6px; margin: 0 0 2px; }
.ch-link.next { padding: 10px 12px; border: 1px solid var(--accent-muted); border-radius: var(--radius-sm); background: var(--accent-subtle); }
.ch-link-title { font-size: var(--font-row-desc); font-weight: 600; color: var(--text-bright); }
.ch-link-desc { margin: 0; font-size: var(--font-row-desc); color: var(--text-secondary); line-height: 1.4; }
.ch-link-summary { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: var(--font-row-desc); color: var(--text-secondary); }
.ch-link-error { color: var(--danger-fg); overflow-wrap: anywhere; }

.ch-section-hint { margin: 0 0 8px; font-size: var(--font-row-desc); color: var(--text-secondary); }
</style>
