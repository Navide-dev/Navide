<script setup lang="ts">
import { computed, inject, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { CLI_AGENT_SPECS } from '@navide/plugin-shell'
import {
  cliAccountDirActionsKey,
  cliAccountSwitchKey,
  tLogin,
  type useCliProfiles,
  type CliProfile,
} from '../composables/useCliProfiles'
import { useNotify, vTruncate } from '@navide/plugin-ui/foundation'
import {
  accountUsageFor,
  absentSessionNote,
  formatRemaining,
  formatResetAbsolute,
  formatResetCountdown,
  refreshUsage,
  remainingTier,
  TRANSLATED_REFRESH_STATUSES,
  usageBackendConnected,
  usageFor,
  usageVersion,
  type UsageSnapshot,
  type UsageWindow,
} from '../composables/useUsage'
import { i18n } from '@navide/plugin-ui/foundation'
import { relativeTime } from '../lib/relativeTime'
import { DEFAULT_SLOT_ID, FOLLOW_SWITCH_AGENT } from '../lib/accountFollowSwitch'
import { loginDaysLeft } from '../lib/identityNotices'
import SettingsNotice from './settings/SettingsNotice.vue'
import AddAccountPanel from './accounts/AddAccountPanel.vue'
import ApiKeyDetail from './accounts/ApiKeyDetail.vue'
import AutoContinueBlock from './accounts/AutoContinueBlock.vue'
import { apiKeyAccountCalls, isApiKeyProfile, type ApiKeyProfile } from './accounts/apiKeyAccount'
import { fetchAccountStatus, type AccountStatus, type ApiKeySpendRow } from './accounts/accountStatus'
import type { useBackend } from '../composables/useBackend'

const props = defineProps<{
  api: ReturnType<typeof useCliProfiles>
  /** True when a workspace is open. Sign-in spawns a login pane inside the
   *  workspace, so without one the flow dead-ends — block it up front
   *  (before the profile row is created) instead of leaving an orphan row. */
  workspaceOpen?: boolean
  /** Carries the API key messages. Without it the page cannot add accounts. */
  backend?: ReturnType<typeof useBackend>
}>()

// Asks the app shell to open a terminal pane running the agent's CLI so the
// user can complete the CLI's own sign-in flow (it opens the browser itself).
// With `loginProfileId` set, the pane runs in that profile's isolated login
// home: the credentials land in the profile's slot without switching the
// active account or touching running panes. Without it, the login runs live
// (active account / built-in Default).
const emit = defineEmits<{ (e: 'login', agentKey: string, loginProfileId?: string): void }>()

const { error } = props.api

// ── Two columns: the list on the left, the selected account on the right ─────
// Every login card stays mounted and the unselected ones are hidden, so the
// cards and everything they do are the same as before. An API key account is
// a row like any other; only its right column differs.
type AccountSelection =
  | { type: 'account'; agentKey: string; profileId: string | null }
  | { type: 'add' }

const apiKeyCalls = props.backend ? apiKeyAccountCalls(props.backend) : null
const selection = ref<AccountSelection | null>(null)
const listQuery = ref('')
const addAgent = ref('')

const listAgents = computed(() => CLI_AGENT_SPECS.filter((s) => supported(s.agentKey) || keyOnly(s.agentKey)))

/** A CLI with no sign-in accounts: it lists its API key accounts only. */
function keyOnly(agentKey: string): boolean {
  return props.api.apiKeyOnlyAgents?.value?.includes(agentKey) === true
}

function agentLabel(agentKey: string): string {
  return CLI_AGENT_SPECS.find((s) => s.agentKey === agentKey)?.label ?? agentKey
}

function firstAccount(): AccountSelection | null {
  const agent = listAgents.value[0]
  return agent ? { type: 'account', agentKey: agent.agentKey, profileId: props.api.defaultProfileId(agent.agentKey) } : null
}

// With nothing chosen yet, or the chosen account gone, the first CLI's active
// account is showing. A new account is chosen before its broadcast arrives.
const effectiveSelection = computed<AccountSelection | null>(() => {
  const chosen = selection.value
  if (chosen?.type === 'account' && chosen.profileId && !props.api.findProfile(chosen.profileId)) return firstAccount()
  return chosen ?? firstAccount()
})

function isSelectedAccount(agentKey: string, profileId: string | null): boolean {
  const chosen = effectiveSelection.value
  return chosen?.type === 'account' && chosen.agentKey === agentKey && chosen.profileId === profileId
}

const selectedApiKey = computed<ApiKeyProfile | null>(() => {
  const chosen = effectiveSelection.value
  if (chosen?.type !== 'account' || !chosen.profileId) return null
  const profile = props.api.findProfile(chosen.profileId)
  return isApiKeyProfile(profile) ? profile : null
})

function agentSelected(agentKey: string): boolean {
  const chosen = effectiveSelection.value
  return chosen?.type === 'account' && chosen.agentKey === agentKey && !selectedApiKey.value
}

// A CLI nobody has signed in to is one line under a shared heading, after the
// CLIs that have accounts.
function agentIsBare(agentKey: string): boolean {
  return props.api.profilesForAgent(agentKey).length === 0 && cardSaysSignedOut(agentKey, null)
}

const rowAgents = computed(() => [
  ...listAgents.value.filter((s) => !agentIsBare(s.agentKey)),
  ...listAgents.value.filter((s) => agentIsBare(s.agentKey)),
])

function firstBareAgent(agentKey: string): boolean {
  return rowAgents.value.find((s) => agentIsBare(s.agentKey) && listProfiles(s.agentKey).length > 0)?.agentKey === agentKey
}

function rowTitle(agentKey: string, profile: CliProfile | null): string {
  if (agentIsBare(agentKey)) return agentLabel(agentKey)
  return isApiKeyProfile(profile) ? profile.name : cardTitle(agentKey, profile)
}

function rowKind(agentKey: string, profile: CliProfile | null): string {
  if (isApiKeyProfile(profile)) return `${t('settings.accounts.api-keys.kind')} · ${profile.last4}`
  return cardSaysSignedOut(agentKey, profile) ? t('settings.accounts.cli.not-signed-in') : t('settings.accounts.api-keys.list.login')
}

// The second line of a row: a login that no longer works replaces "Signed in"
// (and the in-use dot); one Navide has not been able to check follows it.
const accountStatus = ref<AccountStatus | null>(null)

async function loadAccountStatus(): Promise<void> {
  if (!props.backend) return
  const status = await fetchAccountStatus(props.backend)
  if (status) accountStatus.value = status
}

function rowLoginNote(agentKey: string, profile: CliProfile | null): { text: string; tone: string } | null {
  if (isApiKeyProfile(profile) || cardSaysSignedOut(agentKey, profile)) return null
  const state = accountStatus.value?.loginStates?.[agentKey]?.[profile?.id ?? DEFAULT_SLOT_ID]
  if (state === 'expired') return { text: t('settings.accounts.api-keys.list.login-expired'), tone: 'expired' }
  if (state === 'unknown') return { text: t('settings.accounts.api-keys.list.login-unknown'), tone: 'unknown' }
  return null
}

const selectedApiKeySpend = computed<{ row: ApiKeySpendRow; since: string } | null>(() => {
  const spend = accountStatus.value?.apiKeySpend
  const id = selectedApiKey.value?.id
  if (!spend?.available || !id) return null
  const row = spend.accounts.find((a) => a.profileId === id)
  return row ? { row, since: spend.since } : null
})

function listProfiles(agentKey: string): (CliProfile | null)[] {
  const query = listQuery.value.trim().toLowerCase()
  return orderedCards(agentKey).filter(
    (p) => !query || [rowTitle(agentKey, p), agentLabel(agentKey)].some((part) => part.toLowerCase().includes(query)),
  )
}

// The figure on a row is quota left. An API key account has none to show.
function rowValue(agentKey: string, profile: CliProfile | null): { text: string; tier: string } {
  if (isApiKeyProfile(profile)) return { text: '', tier: '' }
  const usage = cardUsage(agentKey, profile?.id ?? null)
  return usage && !usage.noData ? { text: usage.big, tier: usage.tier } : { text: '', tier: '' }
}

function rowInUse(agentKey: string, profile: CliProfile | null): boolean {
  if (!isApiKeyProfile(profile) && cardSaysSignedOut(agentKey, profile)) return false
  return (props.api.newPaneProfileId?.(agentKey) ?? props.api.defaultProfileId(agentKey)) === (profile?.id ?? null)
}

function startAdd(): void {
  const chosen = effectiveSelection.value
  addAgent.value = (chosen?.type === 'account' ? chosen.agentKey : addAgent.value) || (listAgents.value[0]?.agentKey ?? '')
  selection.value = { type: 'add' }
}

// The key just saved: its detail asks once whether new panes should use it.
const offerKeyId = ref('')

function apiKeySaved(profile: ApiKeyProfile): void {
  selection.value = { type: 'account', agentKey: profile.agentKey, profileId: profile.id }
  offerKeyId.value = profile.id
}

// An API key account of a CLI that can give one pane its own key is chosen
// for new panes (set_pane_default), never swapped in for everyone. Any other
// CLI switches as usual.
function apiKeyPerPane(agentKey: string): boolean {
  return agentKey === 'claude' || props.api.apiKeyAgents.value[agentKey]?.perPane === true
}

function apiKeyInUse(profile: ApiKeyProfile): boolean {
  return apiKeyPerPane(profile.agentKey)
    ? props.api.paneDefaults.value[profile.agentKey] === profile.id
    : props.api.defaultProfileId(profile.agentKey) === profile.id
}

async function setApiKeyPaneDefault(profile: ApiKeyProfile, profileId: string | null): Promise<void> {
  if (switching.value !== null) return
  switching.value = switchRowKey(profile.agentKey, profile.id)
  try {
    const res = await props.api.setPaneDefault(profile.agentKey, profileId)
    if (res.ok) return
    if (res.code === 'ACCOUNT_DIR_SIGNED_OUT') toast(t('settings.accounts.api-keys.detail.pane-unavailable'), { type: 'error' })
    else if (res.message) toast(res.message, { type: 'error' })
  } finally {
    switching.value = null
  }
}

async function switchToApiKey(profile: ApiKeyProfile): Promise<void> {
  if (apiKeyPerPane(profile.agentKey)) await setApiKeyPaneDefault(profile, profile.id)
  else await requestSetDefault(profile.agentKey, profile.id)
}

function supported(agentKey: string): boolean {
  return props.api.supportedAgents.value.includes(agentKey)
}

// ── Card identity (cards are named by who is signed in, not a custom label) ──
function rowIdentity(agentKey: string, profileId: string | null) {
  return props.api.identityFor(agentKey, profileId)
}

function rowName(agentKey: string, profile: CliProfile | null): string {
  const identity = rowIdentity(agentKey, profile?.id ?? null)
  if (identity?.email) return identity.email
  // Signed in but the CLI stores no identity (kimi): fall back to the label.
  if (identity?.signedIn) return profile?.name ?? t('cli-account.default')
  return profile ? t('settings.accounts.cli.not-signed-in') : t('cli-account.default')
}

// The card's headline: the user's own name for the account when they gave it
// one, the signed-in identity otherwise. With an alias the identity moves to
// the line below rather than disappearing — for the vendors that expose an
// email it is still how the account is recognised elsewhere.
function cardAlias(agentKey: string, profile: CliProfile | null): string {
  return props.api.aliasFor(agentKey, profile?.id ?? null) ?? ''
}

function cardTitle(agentKey: string, profile: CliProfile | null): string {
  return cardAlias(agentKey, profile) || signedOutName(agentKey, profile) || rowName(agentKey, profile)
}

// A signed-out account keeps the name it was saved under as its headline, so
// the row still says which account it is; "Not signed in" goes on the line below.
function signedOutName(agentKey: string, profile: CliProfile | null): string {
  return profile && cardSaysSignedOut(agentKey, profile) ? profile.name : ''
}

function cardSubtitle(agentKey: string, profile: CliProfile | null): string {
  return cardAlias(agentKey, profile) ? rowName(agentKey, profile) : ''
}

// A signed-out card (the same test that disables Refresh Quota) says so once
// ("Not signed in") and offers Sign In: no quota placeholder, no "can't
// refresh" line and no Refresh Quota beside it.
function cardSignedOut(agentKey: string, profile: CliProfile | null): boolean {
  const profileId = profile?.id ?? null
  return rowIdentity(agentKey, profileId)?.signedIn === false || cardUsage(agentKey, profileId)?.cantRefresh === true
}

// The title, subtitle or Default's meta line already reads "Not signed in".
function cardSaysSignedOut(agentKey: string, profile: CliProfile | null): boolean {
  if (!profile) return rowIdentity(agentKey, null)?.signedIn !== true
  return rowName(agentKey, profile) === t('settings.accounts.cli.not-signed-in')
}

// ── Renaming a card ──────────────────────────────────────────────────────────
// One row at a time, keyed by agent + slot because slot ids are unique but the
// built-in Default's "__default__" repeats across vendors. The field holds the
// ALIAS only: empty clears it and the card falls back to the identity.
const renamingKey = ref<string | null>(null)
const renameDraft = ref('')
const renameInput = ref<HTMLInputElement | null>(null)
// Esc must not be undone by the blur it causes.
let renameAborted = false

function slotKey(agentKey: string, profile: CliProfile | null): string {
  return `${agentKey}/${profile?.id ?? '__default__'}`
}

// ── Account order: drag a card to rank the agent's accounts ────────────────
// Automatic switching tries them top to bottom (cli_profiles.reorder).

/** The agent's cards in the user's order; null = the built-in Default. */
function orderedCards(agentKey: string): (CliProfile | null)[] {
  return props.api.orderedSlotIds(agentKey).flatMap((id) => {
    if (id === null) return keyOnly(agentKey) ? [] : [null]
    const profile = props.api.findProfile(id)
    return profile ? [profile] : []
  })
}

const orderDragKey = ref('')
const orderDragOverKey = ref('')

function onOrderDragStart(e: DragEvent, agentKey: string, profile: CliProfile | null): void {
  orderDragKey.value = slotKey(agentKey, profile)
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'move'
    e.dataTransfer.setData('text/plain', orderDragKey.value)
  }
}

function onOrderDragOver(e: DragEvent, agentKey: string, profile: CliProfile | null): void {
  const key = slotKey(agentKey, profile)
  // Only within one agent: another vendor's accounts are not a target.
  if (!orderDragKey.value || orderDragKey.value === key || !orderDragKey.value.startsWith(`${agentKey}/`)) return
  e.preventDefault()
  orderDragOverKey.value = key
}

function onOrderDragLeave(agentKey: string, profile: CliProfile | null): void {
  if (orderDragOverKey.value === slotKey(agentKey, profile)) orderDragOverKey.value = ''
}

function onOrderDragEnd(): void {
  orderDragKey.value = ''
  orderDragOverKey.value = ''
}

async function onOrderDrop(agentKey: string, profile: CliProfile | null): Promise<void> {
  const from = orderDragKey.value
  const to = slotKey(agentKey, profile)
  onOrderDragEnd()
  if (!from || from === to) return
  const ids = props.api.orderedSlotIds(agentKey)
  const keys = ids.map((id) => `${agentKey}/${id ?? '__default__'}`)
  const fi = keys.indexOf(from)
  const ti = keys.indexOf(to)
  if (fi < 0 || ti < 0) return
  ids.splice(ti, 0, ids.splice(fi, 1)[0])
  const result = await props.api.setSlotOrder(agentKey, ids)
  if (!result.ok) {
    toast(t('settings.accounts.cli.order-failed', { message: result.message ?? '' }), { type: 'error' })
  }
}

function setRenameInput(el: unknown): void {
  renameInput.value = (el as HTMLInputElement | null) ?? null
}

function startRename(agentKey: string, profile: CliProfile | null): void {
  renamingKey.value = slotKey(agentKey, profile)
  renameDraft.value = cardAlias(agentKey, profile)
  renameAborted = false
  void nextTick(() => {
    renameInput.value?.focus()
    renameInput.value?.select()
  })
}

function cancelRename(): void {
  renameAborted = true
  renamingKey.value = null
}

async function commitRename(agentKey: string, profile: CliProfile | null): Promise<void> {
  if (renameAborted || renamingKey.value !== slotKey(agentKey, profile)) return
  const name = renameDraft.value.trim()
  renamingKey.value = null
  await props.api.rename(profile?.id ?? '__default__', name, agentKey)
}

// ── Duplicate accounts (two rows storing the same login) ─────────────────────
// Which rows duplicate which comes from the backend: the active row's identity
// is the LIVE account rather than its own snapshot, so comparing the identities
// the cards display would both invent pairs and miss real ones.
function rowDuplicate(agentKey: string, profileId: string | null) {
  return props.api.duplicateFor(agentKey, profileId)
}

// Duplicate cards all display the same email, so the warning names the rows by
// their internal label — the only thing that tells them apart.
function rowLabel(profile: CliProfile | null): string {
  return profile?.name ?? t('cli-account.default')
}

/** The other rows holding this row's account, labeled and comma-joined. */
function duplicateOthers(agentKey: string, profileId: string | null): string {
  const dup = rowDuplicate(agentKey, profileId)
  if (!dup) return ''
  const self = profileId ?? '__default__'
  return dup.slotIds
    .filter((id) => id !== self)
    .map((id) =>
      id === '__default__' ? t('cli-account.default') : (props.api.findProfile(id)?.name ?? id),
    )
    .join(', ')
}

// Sign-in spawns a login pane inside the current workspace; without one the
// flow dead-ends in the app shell. Block early — BEFORE creating a profile
// row — so a click can't leave an orphan "Not signed in" row behind.
function requireWorkspace(): boolean {
  if (props.workspaceOpen) return true
  toast(t('settings.accounts.cli.login-no-workspace'), { type: 'error' })
  return false
}

// ── Add account: create an empty slot, then start its isolated CLI login ────
const saving = ref(false)
/** Provider picked per multi-scope vendor (opencode, pi, …); empty = not yet
 *  chosen. The list comes from the backend's capability — never typed here. */
const newAccountScope = ref<Record<string, string>>({})

function scopeChoices(agentKey: string): string[] {
  return props.api.scopesFor(agentKey)
}

/** A vendor whose sign-in replaces the live credential while it runs asks
 *  first: the user is told what moves (the live credential, temporarily),
 *  what comes back (the current account, when the sign-in completes) and
 *  what does not happen (no switch until they switch). Isolated sign-ins
 *  ask nothing. The backend still refuses while panes of the CLI run or a
 *  sign-in is already going; nothing here forces past that. */
async function confirmGlobalLogin(agentKey: string): Promise<boolean> {
  if (!props.api.loginIsGlobal(agentKey)) return true
  const agent = CLI_AGENT_SPECS.find((s) => s.agentKey === agentKey)?.label ?? agentKey
  const activeId = props.api.defaultProfileId(agentKey)
  const current = rowName(agentKey, activeId ? (props.api.findProfile(activeId) ?? null) : null)
  return confirm(tLogin('settings.accounts.cli.global-login-body', { agent, current }), {
    title: tLogin('settings.accounts.cli.global-login-title'),
    confirmText: tLogin('settings.accounts.cli.global-login-confirm'),
    cancelText: tLogin('settings.accounts.cli.global-login-cancel'),
  })
}

/** Switching to an empty built-in Default restores nothing, so the live login
 *  is cleared (the outgoing account stays in its own slot). Ask before a
 *  Sign In on that row takes that switch. */
async function confirmEmptyDefaultSignIn(agentKey: string): Promise<boolean> {
  if (rowIdentity(agentKey, null)?.signedIn) return true
  const agent = CLI_AGENT_SPECS.find((s) => s.agentKey === agentKey)?.label ?? agentKey
  const activeId = props.api.defaultProfileId(agentKey)
  const current = rowName(agentKey, activeId ? (props.api.findProfile(activeId) ?? null) : null)
  return confirm(t('settings.accounts.cli.default-sign-in-body', { agent, current }), {
    title: t('settings.accounts.cli.default-sign-in-title'),
    confirmText: t('settings.accounts.cli.default-sign-in-confirm'),
    cancelText: t('settings.accounts.cli.cancel'),
  })
}

/** The built-in Default shrinks to one line while it holds no login and is
 *  not the active account. Active and empty (a fresh install) it stays a full
 *  card: that is where the first sign-in happens. */
function defaultCollapsed(agentKey: string): boolean {
  return props.api.defaultProfileId(agentKey) !== null && !rowIdentity(agentKey, null)?.signedIn
}

async function addAccount(agentKey: string): Promise<void> {
  if (saving.value) return
  if (!requireWorkspace()) return
  // Before the row exists: a declined warning must leave no orphan slot.
  if (!(await confirmGlobalLogin(agentKey))) return
  const scopes = scopeChoices(agentKey)
  const scope = scopes.length > 0 ? (newAccountScope.value[agentKey] || scopes[0]) : null
  if (scopes.length > 0 && !scopes.includes(scope ?? '')) {
    toast(t('cli-account.preflight-unknown-scope', { agent: agentKey }), { type: 'error' })
    return
  }
  saving.value = true
  try {
    // Auto-named — rows display the signed-in identity, names are internal.
    // Unique against EXISTING auto names (max N + 1, "Account 1" being the
    // built-in Default): deletions leave gaps, so length-based numbering
    // could mint a duplicate label — indistinguishable rows for agents whose
    // credentials carry no identity (kimi falls back to the name).
    const nums = props.api
      .profilesForAgent(agentKey)
      .map((p) => /^Account (\d+)$/.exec(p.name))
      .filter((m): m is RegExpExecArray => m !== null)
      .map((m) => Number(m[1]))
    const name = `Account ${nums.length ? Math.max(...nums) + 1 : 2}`
    const created = await props.api.create(agentKey, name, scope)
    if (!created) return
    emit('login', agentKey, created.id)
  } finally {
    saving.value = false
  }
}

// ── Sign in on an existing row (fresh Default, or retry an abandoned login) ──
async function signIn(agentKey: string, profileId: string | null): Promise<void> {
  if (!requireWorkspace()) return
  const activeId = props.api.defaultProfileId(agentKey)
  if (profileId !== null && profileId !== activeId) {
    // Non-active profile: no account switch. For an isolated vendor the
    // sign-in runs in a private home and running panes keep their
    // credentials; for a global one the live credential is replaced for the
    // duration, which the user is asked about first.
    if (!(await confirmGlobalLogin(agentKey))) return
    emit('login', agentKey, profileId)
    return
  }
  // Non-active built-in Default the backend can isolate: signs in in its own
  // slot like any other account; the active account and every pane stay put,
  // and switching to it stays the user's choice.
  if (activeId !== profileId && props.api.defaultSignInIsolated(agentKey)) {
    emit('login', agentKey, DEFAULT_SLOT_ID)
    return
  }
  // Active profile: live login (harvested into the slot by the usage poller).
  // Any other non-active Default (a global or per-provider vendor, or claude
  // while the Default owns the real ~/.claude) still switches first.
  if (activeId !== profileId) {
    if (!(await confirmEmptyDefaultSignIn(agentKey))) return
    if (!(await requestSetDefault(agentKey, profileId))) return
  }
  emit('login', agentKey)
}

// ── A sign-in nearing its end (identity notice): days left and a re-sign-in ──
function cardLoginDays(agentKey: string, p: { id: string } | null | undefined): number | null {
  return loginDaysLeft(agentKey, p?.id ?? '__default__')
}

/** The sign-in the notice's "Sign in again" opens: a managed account's own
 *  sign-in pane; the built-in Default signs in as its card always has. */
function signInBeforeEnd(agentKey: string, profileId: string | null): void {
  if (profileId === null) {
    void signIn(agentKey, null)
    return
  }
  if (!requireWorkspace()) return
  emit('login', agentKey, profileId)
}

// ── Sign in inside the account's own folder (Claude) ────────────────────────
// Claude Code reports quota only for the account it runs as, so a parked
// account has no live figure — unless it is also signed in inside its own
// config dir, which the poller reads on its own. The main window owns that
// sign-in flow (it spawns the login pane); this pane only offers it.
const dirActions = inject(cliAccountDirActionsKey, null)

function accountDirSignedIn(agentKey: string, profileId: string | null): boolean {
  return !!props.api.accountDirFor?.(agentKey, profileId)?.signedIn
}

// ── New panes in the account's own folder (Claude) ──────────────────────────
// The recommended way to use a second claude account: new panes start in its
// own config dir (set_pane_default) while the live login and every open pane
// stay where they are. A live switch moves every pane on the current account,
// and switching back restores a snapshot that may need one more sign-in.
function isNewPaneDir(agentKey: string, profileId: string): boolean {
  return props.api.paneDefaults?.value?.[agentKey] === profileId
}

function showsDirGuidance(agentKey: string, profileId: string | null): boolean {
  return (
    agentKey === FOLLOW_SWITCH_AGENT &&
    profileId !== null &&
    props.api.defaultProfileId(agentKey) !== profileId &&
    !isNewPaneDir(agentKey, profileId)
  )
}

async function setNewPaneDir(agentKey: string, profileId: string | null): Promise<void> {
  if (switching.value !== null) return
  switching.value = switchRowKey(agentKey, profileId)
  try {
    const res = await props.api.setPaneDefault(agentKey, profileId)
    if (res.ok) return
    if (res.code === 'ACCOUNT_DIR_SIGNED_OUT') toast(t('settings.accounts.cli.dir-new-panes-unavailable'), { type: 'error' })
    else if (res.message) toast(res.message, { type: 'error' })
  } finally {
    switching.value = null
  }
}

function canSignInDir(agentKey: string, profileId: string | null): boolean {
  return (
    !!dirActions &&
    agentKey === 'claude' &&
    profileId !== null &&
    !!rowIdentity(agentKey, profileId)?.signedIn &&
    !accountDirSignedIn(agentKey, profileId)
  )
}

// Once the folder is signed in, the card shows the folder's login. The email
// the card showed before is remembered at the click so a sign-in with another
// account can be pointed out (a warning only — nothing is blocked). Settings
// closes when the login pane opens, so this has to outlive the component.
const DIR_EXPECTED_EMAIL_KEY = 'navide.cliAccountDirExpectedEmail'

function readExpectedEmails(): Record<string, string> {
  try {
    const raw = JSON.parse(localStorage.getItem(DIR_EXPECTED_EMAIL_KEY) ?? '{}')
    return raw && typeof raw === 'object' ? raw : {}
  } catch {
    return {}
  }
}

function signInDir(agentKey: string, profileId: string): void {
  if (!dirActions || !requireWorkspace()) return
  const email = rowIdentity(agentKey, profileId)?.email
  if (email) {
    try {
      localStorage.setItem(
        DIR_EXPECTED_EMAIL_KEY,
        JSON.stringify({ ...readExpectedEmails(), [profileId]: email }),
      )
    } catch {
      // No storage: the sign-in still works, only the mismatch check is lost.
    }
  }
  dirActions.signIn(agentKey, profileId)
}

function dirEmailMismatch(
  agentKey: string,
  profileId: string | null,
): { dirEmail: string; expected: string } | null {
  if (profileId === null || !accountDirSignedIn(agentKey, profileId)) return null
  const dirEmail = props.api.accountDirFor?.(agentKey, profileId)?.email
  const expected = readExpectedEmails()[profileId]
  if (!dirEmail || !expected || dirEmail.toLowerCase() === expected.toLowerCase()) return null
  return { dirEmail, expected }
}

// ── Set default ──────────────────────────────────────────────────────────────
const { toast, confirm } = useNotify()
const t = i18n.global.t

// Main window provides the quiescence-aware switch (confirm + force + pane
// restart); without it fall back to plain setDefault.
const switchAccount = inject(cliAccountSwitchKey, null)

// The swap round-trips to the backend (30s timeout) and may stop for a confirm
// dialog. Hold the target row so its button reads as busy and a second click
// can't start a competing switch — `signIn` routes through here too.
const switching = ref<string | null>(null)

function switchRowKey(agentKey: string, profileId: string | null): string {
  return `${agentKey}:${profileId ?? '__default__'}`
}

async function requestSetDefault(agentKey: string, profileId: string | null): Promise<boolean> {
  if (switching.value !== null) return false
  switching.value = switchRowKey(agentKey, profileId)
  try {
    const res = switchAccount
      ? await switchAccount(agentKey, profileId)
      : await props.api.setDefault(agentKey, profileId)
    if (res.ok) {
      // Re-poll so the card's quota reflects the newly active account.
      refreshUsage()
      return true
    }
    // Every refusal with a message gets toasted — including ones the
    // composable also mirrors into its banner (PROFILE_SWAP_FAILED and other
    // faults). The banner sits above the per-agent sections and scrolls out
    // of view once you're looking at a specific agent's row, so relying on it
    // alone left the click looking like it did nothing (2026-09-17). A
    // declined confirm has no message (stay silent).
    if (res.message) {
      toast(res.message, { type: 'error' })
    }
    return false
  } finally {
    switching.value = null
  }
}

// ── Delete confirm ───────────────────────────────────────────────────────────
const confirmRemoveId = ref<string | null>(null)

async function remove(id: string | null, agentKey: string): Promise<void> {
  const ok = await props.api.remove(id, agentKey)
  if (ok) confirmRemoveId.value = null
}

function windowRemaining(w: UsageWindow): number {
  return Math.max(0, Math.min(100, 100 - w.usedPercent))
}

/** General account windows (not per-model buckets) — same headline pick as
 *  UsageBadge so both surfaces agree on the big number. */
const HEADLINE_KINDS = new Set(['session', 'weekly', 'monthly'])

function headlineWindow(snap: UsageSnapshot): UsageWindow | undefined {
  return snap.windows.find((w) => HEADLINE_KINDS.has(w.kind)) ?? snap.windows[0]
}

interface CardUsage {
  expired: boolean
  noData: boolean
  cached: boolean
  pending: boolean
  resetExpired: boolean
  big: string
  tier: 'ok' | 'warn' | 'crit'
  headLabel: string
  windows: UsageWindow[]
  foot: string
  lastSuccess: string
  /** How long ago the last good read was ("12 hours ago"). */
  lastSuccessAgo: string
  updated: string
  /** How long ago the current reading was taken ("8 minutes ago"). */
  updatedAgo: string
  refreshStatus: string
  /** The whole refresh line: a status label after "Refresh:", or a sentence
   *  of its own when the status alone would read as jargon. */
  refreshLine: string
  /** The refresh line says the account is not signed in, so a refresh
   *  cannot read anything: the card's Refresh Quota is shown disabled. */
  cantRefresh: boolean
  refreshError: string
  notMeasuredHint: boolean
}

/** Display model for a card's quota area; undefined hides the area. */
function cardUsage(agentKey: string, profileId: string | null): CardUsage | undefined {
  const accountSnap = accountUsageFor(agentKey, profileId)
  const isActive = props.api.defaultProfileId(agentKey) === profileId
  const snap = accountSnap ?? (isActive ? usageFor(agentKey) : undefined)
  if (!snap) return undefined
  const cached = snap.stale === true
  const windows = snap.windows.filter((w) => !w.expired)
  const currentSnap = { ...snap, windows }
  const head = headlineWindow(currentSnap)
  const refreshStatus = refreshStatusLabel(snap.refreshStatus ?? snap.status)
  const cantRefresh = (snap.refreshStatus ?? snap.status) === 'no-credentials'
  const refreshLine = cantRefresh
    ? t('usage.refresh-not-signed-in')
    : t('usage.refresh-status', { status: refreshStatus })
  const base = {
    expired: snap.status === 'expired' || snap.refreshStatus === 'expired',
    cached,
    // A read is in flight for this account (it just became active). Whatever
    // the card shows below is an earlier reading until that lands. With the
    // backend gone that answer can no longer arrive, so stop promising it.
    pending: snap.refreshPending === true && usageBackendConnected(),
    resetExpired: cached && windows.length === 0 && snap.windows.length > 0,
    lastSuccess: formatResetAbsolute(snap.lastSuccessAt ?? snap.fetchedAt),
    lastSuccessAgo: agoText(snap.lastSuccessAt ?? snap.fetchedAt),
    // When a current figure was read; a cached one says so on its own line.
    updated: !cached && snap.status === 'ok' ? formatResetAbsolute(snap.fetchedAt) : '',
    updatedAgo: agoText(snap.fetchedAt),
    refreshStatus,
    refreshLine,
    cantRefresh,
    notMeasuredHint:
      (snap.refreshStatus ?? snap.status) === 'not-measured' && canSignInDir(agentKey, profileId),
    // The backend's sentence for why the last read failed. `refreshStatus`
    // collapses a timeout, a dead token and an outdated CLI into the same
    // "unavailable"; this is the part that says which one it was.
    refreshError: snap.refreshPending === true ? '' : (snap.error ?? ''),
  }
  if (!head)
    return {
      ...base,
      noData: !base.resetExpired,
      big: '',
      tier: 'ok',
      headLabel: '',
      windows: [],
      foot: '',
    }
  const rem = windowRemaining(head)
  return {
    ...base,
    noData: false,
    big: formatRemaining(rem),
    tier: remainingTier(rem),
    headLabel: t('usage.window-left', { label: windowLabel(head) }),
    windows,
    foot: cardFoot(currentSnap),
  }
}

function refreshStatusLabel(status: string): string {
  return TRANSLATED_REFRESH_STATUSES.has(status) ? t(`usage.refresh-status-${status}`) : status
}

/** Window label in the UI language. The backend names Claude's windows after
 *  the CLI's own English panel; any other label is shown as sent. */
function windowLabel(w: UsageWindow): string {
  if (w.label === 'Session (5h)') return t('usage.window-claude-session')
  if (w.label === 'Weekly (all models)') return t('usage.window-claude-weekly')
  const model = w.kind === 'weekly-model' ? /^Weekly \((.+)\)$/.exec(w.label) : null
  if (model) return t('usage.window-claude-weekly-model', { scope: model[1] })
  return w.label
}

/** Card footer: only what no bar can show — a session window the reading
 *  lacks. Every window's figure and reset time sit beside its own bar. */
function cardFoot(snap: UsageSnapshot): string {
  const note = absentSessionNote(snap)
  return note ? `${t('usage.window-claude-session')} ${t(`usage.window-${note}`)}` : ''
}

/** Beside a bar: what is LEFT — the CLI's own panel prints what is used, so
 *  the word is spelled out rather than implied. */
function windowPctLeft(w: UsageWindow): string {
  return t('usage.window-pct-left', { pct: formatRemaining(windowRemaining(w)) })
}

/** Beside a bar: the reset in local time plus how long until then, or that
 *  it has already passed (a cached reading). Empty when the CLI sent none. */
function windowReset(w: UsageWindow): string {
  const at = formatResetAbsolute(w.resetsAt)
  if (!at) return ''
  const countdown = formatResetCountdown(w.resetsAt)
  return countdown
    ? t('usage.window-reset', { at, countdown })
    : t('usage.window-reset-passed', { at })
}

/** "8 minutes ago" in the UI language; empty for a missing timestamp. */
function agoText(at: string | null | undefined): string {
  const ms = at ? Date.parse(at) : NaN
  if (!Number.isFinite(ms)) return ''
  const { unit, count } = relativeTime(ms, Date.now())
  return t(`time.ago-${unit}`, { count })
}

function barTitle(w: UsageWindow): string {
  const base = t('usage.window-left-used', {
    label: windowLabel(w),
    pct: formatRemaining(windowRemaining(w)),
    used: `${Math.round(w.usedPercent)}%`,
  })
  const countdown = formatResetCountdown(w.resetsAt)
  return countdown ? `${base} · ${t('usage.resets-in', { time: countdown })}` : base
}

// Per-account avatar: first character over a deterministic color picked from
// the profile id, so the same account always gets the same tint (same
// palette as UsageBadge's account switcher).
const AVATAR_COLORS = ['#1f6feb', '#8957e5', '#2da44e', '#bc4c00', '#bf3989', '#1b7c83', '#9e6a03']

function avatarColor(key: string): string {
  let h = 0
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0
  return AVATAR_COLORS[h % AVATAR_COLORS.length]
}

function avatarInitial(label: string): string {
  const s = label.trim()
  return s ? s.charAt(0).toUpperCase() : '?'
}

// ── Manual quota refresh ─────────────────────────────────────────────────────
// A card reading "unavailable" is a read that failed, and the poller then sits
// out a 15-minute cooldown before trying again (reading Claude boots a whole
// CLI, so a failed read is priced like a successful one). `usage.refresh`
// clears that cooldown, which is the only way back to a number without waiting
// — hence a button. The header button clears every cooldown; each account card
// carries its own that clears only that CLI's, so one stale number can be
// re-read without booting every other CLI along with it.
//
// Only an account that can actually be read gets a card button: the one a CLI
// is signed in as, or a Claude account signed in inside its own folder. Any
// other parked account has nothing to ask for (its card says "Not measured").
// Busy is tracked per scope — the header's key is ALL_SCOPE, a card's is its
// `switchRowKey`.
const ALL_SCOPE = '__all__'
// Maps a busy scope to the agent whose read it waits on (null = every agent).
const refreshing = ref(new Map<string, string | null>())
// Safety net only. The poller broadcasts when its cycle ends and that is what
// normally clears a flag; this stops a button latching when no broadcast ever
// comes (poller disabled, backend gone). One Claude read may take up to 180s.
const REFRESH_BUSY_TIMEOUT_MS = 200_000
const refreshBusyTimers = new Map<string, ReturnType<typeof setTimeout>>()

function clearRefreshBusy(scope: string): void {
  refreshing.value.delete(scope)
  const timer = refreshBusyTimers.get(scope)
  if (timer !== undefined) {
    clearTimeout(timer)
    refreshBusyTimers.delete(scope)
  }
}

function startRefresh(scope: string, agentKey?: string, profileId?: string | null): void {
  if (refreshing.value.has(scope)) return
  // Nothing was asked (backend not connected) — going busy would promise an
  // answer that can never arrive.
  if (!refreshUsage(agentKey, profileId)) return
  refreshing.value.set(scope, agentKey ?? null)
  refreshBusyTimers.set(scope, setTimeout(() => clearRefreshBusy(scope), REFRESH_BUSY_TIMEOUT_MS))
}

function refreshQuota(): void {
  startRefresh(ALL_SCOPE)
}

function refreshCardQuota(agentKey: string, profileId: string | null): void {
  startRefresh(switchRowKey(agentKey, profileId), agentKey, profileId)
}

/** A card's own refresh, shown only where a read can actually happen: the
 *  active account of a CLI that reports quota at all, or a Claude account
 *  signed in inside its own folder. */
function canRefreshCard(agentKey: string, profileId: string | null): boolean {
  return (
    (props.api.defaultProfileId(agentKey) === profileId ||
      (agentKey === 'claude' && accountDirSignedIn(agentKey, profileId))) &&
    cardUsage(agentKey, profileId) !== undefined
  )
}

/** True while the backend says a quota read is running — for one agent, or
 *  for any of them when `agentKey` is null (the header's scope). */
function readInFlight(agentKey: string | null): boolean {
  if (agentKey !== null) return usageFor(agentKey)?.refreshPending === true
  return CLI_AGENT_SPECS.some(
    (spec) => usageFor(spec.agentKey)?.refreshPending === true
  )
}

watch(usageVersion, () => {
  // Every payload used to mean "the cycle finished". An account switch now
  // broadcasts one straight away to announce the wait, so clearing on that
  // would put an idle Refresh button above a card reading "reading its quota".
  // The busy timeout still bounds this if no completing payload ever lands.
  for (const [scope, agentKey] of [...refreshing.value]) {
    if (!readInFlight(agentKey)) clearRefreshBusy(scope)
  }
})

onUnmounted(() => {
  for (const timer of refreshBusyTimers.values()) clearTimeout(timer)
  refreshBusyTimers.clear()
})

// Fresh numbers when the pane opens (same nudge UsageBadge sends on switch).
onMounted(() => refreshUsage())
// Login states follow the usage reads; spend follows the accounts.
onMounted(() => void loadAccountStatus())
watch([usageVersion, () => props.api.profiles?.value], () => void loadAccountStatus())
</script>

<template>
  <div class="cli-pane">
    <div class="cli-head">
      <div class="cli-head-text">
        <h3 class="cli-title">{{ $t('settings.accounts.cli.title') }}</h3>
        <p class="cli-hint">{{ $t('settings.accounts.cli.hint') }}</p>
        <details class="cli-more settings-more">
          <summary>{{ $t('settings.accounts.cli.hint-more') }}</summary>
          <p>{{ $t('settings.accounts.cli.hint-detail') }}</p>
        </details>
      </div>
      <button
        class="cli-btn ghost sm cli-refresh"
        :disabled="refreshing.has(ALL_SCOPE)"
        :title="$t('settings.accounts.cli.refresh-quota-hint')"
        @click="refreshQuota"
      >
        {{
          refreshing.has(ALL_SCOPE)
            ? $t('settings.accounts.cli.refreshing-quota')
            : $t('settings.accounts.cli.refresh-quota-all')
        }}
      </button>
    </div>

    <AutoContinueBlock
      :agent-key="effectiveSelection?.type === 'account' ? effectiveSelection.agentKey : FOLLOW_SWITCH_AGENT"
      :accounts="api"
      :backend="backend"
    />

    <SettingsNotice v-if="error" class="cli-banner danger" tone="danger" role="alert" :message="error" />
    <SettingsNotice
      v-if="api.signInsInPlainFile?.value"
      class="cli-banner"
      tone="warning"
      data-testid="cli-plain-file-notice"
      :message="$t('settings.accounts.cli.plain-file-notice')"
    />

    <div class="acct-md">
      <nav class="acct-list" :aria-label="$t('settings.accounts.api-keys.list.aria')">
        <input
          v-model="listQuery"
          class="acct-search"
          type="search"
          :placeholder="$t('settings.accounts.api-keys.list.search')"
          :aria-label="$t('settings.accounts.api-keys.list.search')"
        />
        <div class="acct-rows">
          <template v-for="spec in rowAgents" :key="spec.agentKey">
            <template v-if="listProfiles(spec.agentKey).length > 0">
              <div v-if="!agentIsBare(spec.agentKey)" class="acct-group">{{ spec.label }}</div>
              <div v-else-if="firstBareAgent(spec.agentKey)" class="acct-group">{{ $t('settings.accounts.cli.not-signed-in') }}</div>
              <button
                v-for="p in listProfiles(spec.agentKey)"
                :key="p?.id ?? '__default__'"
                type="button"
                class="acct-row"
                :class="{
                  on: isSelectedAccount(spec.agentKey, p?.id ?? null),
                  dim: !isApiKeyProfile(p) && cardSaysSignedOut(spec.agentKey, p),
                  'order-over': orderDragOverKey === slotKey(spec.agentKey, p),
                }"
                :aria-current="isSelectedAccount(spec.agentKey, p?.id ?? null) ? 'true' : undefined"
                :data-account="slotKey(spec.agentKey, p)"
                :draggable="api.profilesForAgent(spec.agentKey).length > 0 && !keyOnly(spec.agentKey) ? 'true' : undefined"
                :title="api.profilesForAgent(spec.agentKey).length > 0 && !keyOnly(spec.agentKey) ? $t('settings.accounts.cli.order-handle') : undefined"
                @click="selection = { type: 'account', agentKey: spec.agentKey, profileId: p?.id ?? null }"
                @dragstart="onOrderDragStart($event, spec.agentKey, p)"
                @dragend="onOrderDragEnd"
                @dragover="onOrderDragOver($event, spec.agentKey, p)"
                @dragleave="onOrderDragLeave(spec.agentKey, p)"
                @drop.prevent="onOrderDrop(spec.agentKey, p)"
              >
                <span class="acct-row-text">
                  <b v-truncate>{{ rowTitle(spec.agentKey, p) }}</b>
                  <span v-if="!agentIsBare(spec.agentKey)" class="acct-row-kind">
                    <span v-if="rowLoginNote(spec.agentKey, p)?.tone === 'expired'" v-truncate class="acct-row-login" data-login="expired"><span class="expired">{{ rowLoginNote(spec.agentKey, p)!.text }}</span></span>
                    <template v-else>
                      <i v-if="rowInUse(spec.agentKey, p)" class="acct-row-dot" :title="$t('settings.accounts.cli.is-default')"></i>{{ rowKind(spec.agentKey, p) }}
                      <span v-if="rowLoginNote(spec.agentKey, p)" v-truncate class="acct-row-login" :data-login="rowLoginNote(spec.agentKey, p)!.tone">· <span :class="rowLoginNote(spec.agentKey, p)!.tone">{{ rowLoginNote(spec.agentKey, p)!.text }}</span></span>
                    </template>
                  </span>
                </span>
                <span class="acct-row-value" :class="rowValue(spec.agentKey, p).tier">{{ rowValue(spec.agentKey, p).text }}</span>
              </button>
            </template>
          </template>
          <p v-if="listAgents.every((s) => listProfiles(s.agentKey).length === 0)" class="acct-empty">
            {{ $t('settings.accounts.api-keys.list.empty') }}
          </p>
        </div>
        <button
          type="button"
          class="cli-btn ghost sm acct-add"
          :aria-current="effectiveSelection?.type === 'add' ? 'true' : undefined"
          :disabled="!apiKeyCalls"
          @click="startAdd"
        >
          {{ $t('settings.accounts.api-keys.list.add') }}
        </button>
      </nav>

      <div class="acct-detail">
        <AddAccountPanel
          v-if="apiKeyCalls && effectiveSelection?.type === 'add'"
          v-model:agent-key="addAgent"
          :calls="apiKeyCalls"
          :agents="listAgents.map((s) => ({ agentKey: s.agentKey, label: s.label }))"
          :scopes="scopeChoices(addAgent)"
          :scope="newAccountScope[addAgent] ?? ''"
          :key-readable="api.apiKeyAgents?.value?.[addAgent]?.readableByOtherPrograms === true"
          :keys-only="keyOnly(addAgent)"
          :key-scopes="api.apiKeyAgents?.value?.[addAgent]?.scopes ?? []"
          :key-ignored-now="api.apiKeyAgents?.value?.[addAgent]?.keyIgnoredNow === true"
          :key-ignored-scopes="api.apiKeyAgents?.value?.[addAgent]?.keyIgnoredScopes ?? []"
          @update:scope="newAccountScope[addAgent] = $event"
          @subscribe="addAccount"
          @saved="apiKeySaved"
          @cancel="selection = null"
        />
        <ApiKeyDetail
          v-else-if="apiKeyCalls && selectedApiKey"
          :calls="apiKeyCalls"
          :row="selectedApiKey"
          :agent-label="agentLabel(selectedApiKey.agentKey)"
          :in-use="apiKeyInUse(selectedApiKey)"
          :per-pane="apiKeyPerPane(selectedApiKey.agentKey)"
          :switching="switching !== null"
          :offer-use="offerKeyId === selectedApiKey.id"
          :spend="selectedApiKeySpend"
          @dismiss-offer="offerKeyId = ''"
          @switch="switchToApiKey(selectedApiKey!)"
          @stop-using="setApiKeyPaneDefault(selectedApiKey!, null)"
          @deleted="selection = null"
        />

    <!-- Multi-account CLIs first; the rest share one line at the end
         instead of repeating the same sentence under each name. -->
    <section v-for="spec in CLI_AGENT_SPECS.filter((s) => supported(s.agentKey))" v-show="agentSelected(spec.agentKey)" :key="spec.agentKey" class="cli-agent">
      <div class="cli-agent-head">
        <span class="cli-agent-name cli-group-label">{{ spec.label }}</span>
        <select
          v-if="supported(spec.agentKey) && scopeChoices(spec.agentKey).length > 0"
          class="cli-scope-select"
          :data-scope-for="spec.agentKey"
          :aria-label="$t('settings.accounts.cli.new-account-scope')"
          :value="newAccountScope[spec.agentKey] || scopeChoices(spec.agentKey)[0]"
          @change="newAccountScope[spec.agentKey] = ($event.target as HTMLSelectElement).value"
        >
          <option v-for="scope in scopeChoices(spec.agentKey)" :key="scope" :value="scope">{{ scope }}</option>
        </select>
        <button
          v-if="supported(spec.agentKey)"
          class="cli-btn ghost sm cli-agent-add"
          :disabled="saving"
          @click="addAccount(spec.agentKey)"
        >
          {{ $t('settings.accounts.cli.new-account') }}
        </button>
      </div>

      <div class="cli-card-grid">
        <!-- Cards in the user's order (null = the built-in Default, the
             user's real home); dropping a card on another moves it there. -->
        <template v-for="p in orderedCards(spec.agentKey)" :key="p?.id ?? '__default__'">
        <div
          v-if="!p && defaultCollapsed(spec.agentKey)"
          v-show="isSelectedAccount(spec.agentKey, null)"
          class="cli-card cli-card-collapsed"
          :class="{ 'order-over': orderDragOverKey === slotKey(spec.agentKey, p) }"
          @dragover="onOrderDragOver($event, spec.agentKey, p)"
          @dragleave="onOrderDragLeave(spec.agentKey, p)"
          @drop.prevent="onOrderDrop(spec.agentKey, p)"
        >
          <span class="cli-card-collapsed-text" v-truncate>{{
            $t('settings.accounts.cli.default-collapsed')
          }}</span>
          <button
            class="cli-btn ghost sm"
            :disabled="switching !== null"
            @click="signIn(spec.agentKey, null)"
          >
            {{ $t('settings.accounts.cli.sign-in') }}
          </button>
        </div>
        <div
          v-else
          v-show="isSelectedAccount(spec.agentKey, p?.id ?? null)"
          class="cli-card"
          :class="{
            active: api.defaultProfileId(spec.agentKey) === (p?.id ?? null),
            'order-over': orderDragOverKey === slotKey(spec.agentKey, p),
          }"
          @dragover="onOrderDragOver($event, spec.agentKey, p)"
          @dragleave="onOrderDragLeave(spec.agentKey, p)"
          @drop.prevent="onOrderDrop(spec.agentKey, p)"
        >
          <div class="cli-card-head">
            <span
              v-if="api.profilesForAgent(spec.agentKey).length > 0"
              class="cli-card-order"
              draggable="true"
              data-testid="account-order-handle"
              :title="$t('settings.accounts.cli.order-handle')"
              :aria-label="$t('settings.accounts.cli.order-handle')"
              @dragstart="onOrderDragStart($event, spec.agentKey, p)"
              @dragend="onOrderDragEnd"
            >⠿</span>
            <span
              class="cli-card-av"
              :class="{ default: !p, pending: !rowIdentity(spec.agentKey, p?.id ?? null)?.signedIn }"
              :style="p && rowIdentity(spec.agentKey, p.id)?.signedIn ? { background: avatarColor(p.id) } : undefined"
            >
              {{ rowIdentity(spec.agentKey, p?.id ?? null)?.signedIn ? avatarInitial(cardTitle(spec.agentKey, p)) : '' }}
            </span>
            <input
              v-if="renamingKey === slotKey(spec.agentKey, p)"
              :ref="setRenameInput"
              v-model="renameDraft"
              class="cli-card-rename"
              :placeholder="rowName(spec.agentKey, p)"
              :aria-label="$t('settings.accounts.cli.rename')"
              maxlength="64"
              @keydown.enter.prevent="commitRename(spec.agentKey, p)"
              @keydown.esc.prevent="cancelRename"
              @blur="commitRename(spec.agentKey, p)"
            />
            <span
              v-else
              class="cli-card-id"
              v-truncate
              :class="{ dim: p && !rowIdentity(spec.agentKey, p.id)?.signedIn }"
            >
              {{ cardTitle(spec.agentKey, p) }}
            </span>
            <!-- The built-in Default is renamable too: it is a real account
                 like any other, and for a vendor with no email it is the
                 only way to tell it apart. -->
            <button
              v-if="renamingKey !== slotKey(spec.agentKey, p)"
              class="cli-card-rename-btn"
              :title="$t('settings.accounts.cli.rename')"
              :aria-label="$t('settings.accounts.cli.rename')"
              @click="startRename(spec.agentKey, p)"
            >
              ✎
            </button>
            <!-- "Active" beside "Not signed in" reads as a contradiction, so a
                 signed-out card carries no pill at all. -->
            <span
              v-if="api.defaultProfileId(spec.agentKey) === (p?.id ?? null) && rowIdentity(spec.agentKey, p?.id ?? null)?.signedIn"
              class="cli-badge"
            >
              {{ $t('settings.accounts.cli.is-default') }}
            </span>
          </div>
          <!-- With an alias on top, the signed-in identity moves here. -->
          <span v-if="cardSubtitle(spec.agentKey, p)" class="cli-card-meta">{{
            cardSubtitle(spec.agentKey, p)
          }}</span>
          <span v-else-if="signedOutName(spec.agentKey, p)" class="cli-card-meta">{{
            $t('settings.accounts.cli.not-signed-in')
          }}</span>
          <span v-if="!p" class="cli-card-meta">{{
            rowIdentity(spec.agentKey, null)?.signedIn
              ? $t('settings.accounts.cli.default-hint')
              : $t('settings.accounts.cli.not-signed-in')
          }}</span>

          <!-- Another card stores this same account; the user picks which to
               delete (Delete below), we only point it out. -->
          <template
            v-for="d in [rowDuplicate(spec.agentKey, p?.id ?? null)]"
            :key="'dup'"
          >
            <div v-if="d" class="cli-card-dup">
              <span class="cli-card-dup-flag">{{
                $t('settings.accounts.cli.duplicate-flag')
              }}</span>
              <span>{{
                $t('settings.accounts.cli.duplicate-hint', {
                  self: rowLabel(p),
                  others: duplicateOthers(spec.agentKey, p?.id ?? null),
                  email: d.email,
                })
              }}</span>
            </div>
          </template>

          <!-- This sign-in ends soon and cannot be renewed: say when, and sign in again. -->
          <template
            v-for="days in [cardLoginDays(spec.agentKey, p)]"
            :key="'expiry'"
          >
            <div v-if="days !== null" class="cli-card-expiry" data-testid="account-login-expiry">
              <span class="cli-card-expiry-text">{{ $t('settings.accounts.cli.login-ends', { days }, days) }}</span>
              <button
                class="cli-btn ghost sm"
                :disabled="switching !== null"
                @click="signInBeforeEnd(spec.agentKey, p?.id ?? null)"
              >
                {{ $t('identity.notice.sign-in-again') }}
              </button>
            </div>
          </template>

          <!-- Quota area (single-element v-for = local display-model alias). -->
          <template
            v-for="u in [cardUsage(spec.agentKey, p?.id ?? null)]"
            :key="'usage'"
          >
            <template v-if="u && !u.noData">
              <!-- An old reading must not pass for a current one: say so
                   before any figure, and grey the figures below. -->
              <div v-if="u.cached" class="cli-card-cache" role="status">
                <span class="cli-card-cache-title">⚠ {{ $t('usage.stale-title') }}</span>
                <span>{{
                  $t('usage.stale-detail', {
                    time: u.lastSuccess,
                    ago: u.lastSuccessAgo,
                    action: $t('settings.accounts.cli.refresh-quota'),
                  })
                }}</span>
              </div>
              <div v-if="u.resetExpired" class="cli-card-none">
                <span class="cli-card-foot">{{ $t('usage.cached-reset-expired') }}</span>
              </div>
              <template v-else>
                <div class="cli-card-big" :class="[u.tier, { stale: u.cached }]">
                  {{ u.big }}
                  <small>{{ u.headLabel }}</small>
                </div>
                <!-- One window per entry: its name above, its bar, and beside
                     the bar what is left and when it resets. -->
                <div class="cli-card-bars" :class="{ stale: u.cached }">
                  <div v-for="w in u.windows" :key="w.kind + w.label" class="cli-win">
                    <div class="cli-win-name">{{ windowLabel(w) }}</div>
                    <div class="cli-mini-bar" :title="barTitle(w)">
                      <div
                        class="cli-mini-fill"
                        :class="remainingTier(windowRemaining(w))"
                        :style="{ width: windowRemaining(w) + '%' }"
                      ></div>
                    </div>
                    <div class="cli-win-val">
                      <span class="cli-win-pct" :class="remainingTier(windowRemaining(w))">{{
                        windowPctLeft(w)
                      }}</span>
                      <span
                        v-if="windowReset(w)"
                        class="cli-win-reset"
                        :class="{ passed: !formatResetCountdown(w.resetsAt) }"
                      >{{ windowReset(w) }}</span>
                    </div>
                  </div>
                </div>
                <div v-if="u.foot" class="cli-card-foot">{{ u.foot }}</div>
              </template>
              <div v-if="u.pending" class="cli-card-refresh pending">
                {{ $t('usage.reading-now') }}
              </div>
              <div v-else-if="u.cached && !u.cantRefresh" class="cli-card-refresh">
                {{ u.refreshLine }}
              </div>
              <div v-else-if="u.updated" class="cli-card-refresh cli-card-updated">
                {{ $t('usage.data-updated', { time: u.updated, ago: u.updatedAgo }) }}
              </div>
              <div v-if="u.notMeasuredHint" class="cli-card-reason cli-card-dir-hint">
                {{ $t('usage.parked-not-measured-hint') }}
              </div>
              <div v-if="u.refreshError" class="cli-card-reason">
                {{ $t('usage.refresh-error', { reason: u.refreshError }) }}
              </div>
            </template>
            <div
              v-else-if="cardSignedOut(spec.agentKey, p) && !cardSaysSignedOut(spec.agentKey, p)"
              class="cli-card-none"
            >
              <span class="cli-card-foot">{{ $t('settings.accounts.cli.not-signed-in') }}</span>
            </div>
            <div
              v-else-if="(u || rowIdentity(spec.agentKey, p?.id ?? null)?.signedIn) && !cardSignedOut(spec.agentKey, p)"
              class="cli-card-none"
            >
              <span class="cli-card-foot">{{ $t('usage.no-data') }}</span>
              <span v-if="u?.expired" class="cli-card-expired">
                ⚠ {{ $t('usage.expired-tooltip') }}
              </span>
              <span v-if="u?.pending" class="cli-card-refresh pending">
                {{ $t('usage.reading-now') }}
              </span>
              <span v-else-if="u?.refreshStatus" class="cli-card-refresh">
                {{ u.refreshLine }}
              </span>
              <span v-if="u?.notMeasuredHint" class="cli-card-reason cli-card-dir-hint">
                {{ $t('usage.parked-not-measured-hint') }}
              </span>
              <span v-if="u?.refreshError" class="cli-card-reason">
                {{ $t('usage.refresh-error', { reason: u.refreshError }) }}
              </span>
            </div>
          </template>

          <!-- The folder was signed in with another account than this card
               showed: point it out, block nothing. -->
          <template
            v-for="m in [dirEmailMismatch(spec.agentKey, p?.id ?? null)]"
            :key="'dir-mismatch'"
          >
            <div v-if="m" class="cli-card-dup cli-card-dir-mismatch">
              <span>⚠ {{ $t('settings.accounts.cli.dir-email-mismatch', m) }}</span>
            </div>
          </template>

          <div v-if="p && isNewPaneDir(spec.agentKey, p.id)" class="cli-card-reason cli-card-dir-guidance">
            {{ $t('settings.accounts.cli.dir-new-panes-active') }}
          </div>
          <div v-else-if="showsDirGuidance(spec.agentKey, p?.id ?? null)" class="cli-card-reason cli-card-dir-guidance">
            {{
              accountDirSignedIn(spec.agentKey, p?.id ?? null)
                ? $t('settings.accounts.cli.dir-guidance')
                : $t('settings.accounts.cli.dir-guidance-sign-in-first')
            }}
          </div>

          <div class="cli-card-actions">
            <template v-if="confirmRemoveId === (p?.id ?? '__default__')">
              <span class="cli-confirm-text">{{ $t('settings.accounts.cli.delete-confirm') }}</span>
              <button class="cli-btn danger sm" @click="remove(p?.id ?? null, spec.agentKey)">
                {{ $t('settings.accounts.cli.delete') }}
              </button>
              <button class="cli-btn ghost sm" @click="confirmRemoveId = null">
                {{ $t('settings.accounts.cli.cancel') }}
              </button>
            </template>
            <template v-else>
              <button
                v-if="canRefreshCard(spec.agentKey, p?.id ?? null) && !cardSignedOut(spec.agentKey, p)"
                class="cli-btn ghost sm cli-card-refresh-btn"
                :disabled="refreshing.has(switchRowKey(spec.agentKey, p?.id ?? null)) || rowIdentity(spec.agentKey, p?.id ?? null)?.signedIn === false || cardUsage(spec.agentKey, p?.id ?? null)?.cantRefresh === true"
                :title="$t('settings.accounts.cli.refresh-quota-card-hint')"
                @click="refreshCardQuota(spec.agentKey, p?.id ?? null)"
              >
                {{
                  refreshing.has(switchRowKey(spec.agentKey, p?.id ?? null))
                    ? $t('settings.accounts.cli.refreshing-quota')
                    : $t('settings.accounts.cli.refresh-quota')
                }}
              </button>
              <!-- An empty Default has nothing to switch to: switching would
                   only clear the live login. Its Sign In signs in in its own slot
                   where the backend can isolate it, else asks first. -->
              <button
                v-if="
                  api.defaultProfileId(spec.agentKey) !== (p?.id ?? null) &&
                  (p || rowIdentity(spec.agentKey, null)?.signedIn)
                "
                class="cli-btn ghost sm"
                :disabled="switching !== null"
                @click="requestSetDefault(spec.agentKey, p?.id ?? null)"
              >
                {{
                  switching === switchRowKey(spec.agentKey, p?.id ?? null)
                    ? $t('settings.accounts.cli.switching')
                    : $t('settings.accounts.cli.set-default')
                }}
              </button>
              <button
                v-if="!rowIdentity(spec.agentKey, p?.id ?? null)?.signedIn || cardUsage(spec.agentKey, p?.id ?? null)?.expired"
                class="cli-btn ghost sm"
                :disabled="switching !== null"
                @click="signIn(spec.agentKey, p?.id ?? null)"
              >
                {{ $t('settings.accounts.cli.sign-in') }}
              </button>
              <button
                v-if="p && canSignInDir(spec.agentKey, p.id)"
                class="cli-btn ghost sm cli-card-dir-btn"
                :title="$t('settings.accounts.cli.dir-sign-in-hint')"
                @click="signInDir(spec.agentKey, p.id)"
              >
                {{ $t('settings.accounts.cli.dir-sign-in') }}
              </button>
              <button
                v-if="p && spec.agentKey === FOLLOW_SWITCH_AGENT && accountDirSignedIn(spec.agentKey, p.id)"
                class="cli-btn ghost sm cli-card-new-pane-dir-btn"
                :disabled="switching !== null"
                :title="$t('settings.accounts.cli.dir-new-panes-hint')"
                @click="setNewPaneDir(spec.agentKey, isNewPaneDir(spec.agentKey, p.id) ? null : p.id)"
              >
                {{
                  isNewPaneDir(spec.agentKey, p.id)
                    ? $t('settings.accounts.cli.dir-new-panes-clear')
                    : $t('settings.accounts.cli.dir-new-panes')
                }}
              </button>
              <button
                v-if="p || rowIdentity(spec.agentKey, null)?.signedIn"
                class="cli-btn ghost sm"
                @click="confirmRemoveId = (p?.id ?? '__default__')"
              >
                {{ $t('settings.accounts.cli.delete') }}
              </button>
            </template>
          </div>
        </div>
        </template>

      </div>
    </section>
      </div>
    </div>

    <!-- Agents that cannot isolate multiple accounts (e.g. antigravity). -->
    <section v-if="CLI_AGENT_SPECS.some((s) => !supported(s.agentKey) && !keyOnly(s.agentKey))" class="cli-agent cli-unsupported-group">
      <p class="cli-unsupported">{{ $t('settings.accounts.cli.unsupported') }}</p>
      <ul class="cli-unsupported-list">
        <li v-for="spec in CLI_AGENT_SPECS.filter((s) => !supported(s.agentKey) && !keyOnly(s.agentKey))" :key="spec.agentKey" :data-agent="spec.agentKey">{{ spec.label }}</li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.cli-pane { display: flex; flex-direction: column; container-type: inline-size; }
.acct-md {
  display: grid;
  grid-template-columns: minmax(200px, 268px) minmax(0, 1fr);
  min-height: 460px;
  margin-bottom: 18px;
  border: 1px solid var(--border-default);
  border-radius: 8px;
  overflow: hidden;
}
.acct-list { display: flex; flex-direction: column; gap: 6px; min-width: 0; max-height: 620px; padding: 8px; background: var(--bg-subtle); border-right: 1px solid var(--border-muted); }
.acct-search { box-sizing: border-box; width: 100%; min-height: var(--control-h-md); padding: 3px 8px; border: 1px solid var(--border-default); border-radius: 6px; background: var(--bg-canvas); color: var(--text-primary); font-size: var(--font-2xs); }
.acct-search:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: -1px; }
.acct-rows { flex: 1; min-height: 0; overflow-y: auto; }
.acct-group { padding: 8px 6px 3px; font-size: var(--font-2xs); font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-secondary); }
.acct-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; align-items: center; width: 100%; padding: 5px 7px; border: none; border-radius: 6px; background: transparent; color: var(--text-primary); text-align: left; cursor: pointer; }
.acct-row:hover { background: var(--bg-hover); }
.acct-row.on { background: var(--accent-subtle, var(--bg-hover)); }
.acct-row.order-over { box-shadow: inset 0 0 0 2px var(--accent-focus); }
.acct-row:focus-visible, .acct-add:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: -2px; }
.acct-row.dim .acct-row-text b { color: var(--text-secondary); font-weight: 500; }
.acct-row-text { min-width: 0; }
.acct-row-text b { display: block; font-size: var(--font-xs); font-weight: 600; line-height: 1.35; }
.acct-row-kind { display: flex; align-items: center; gap: 5px; font-size: var(--font-2xs); line-height: 1.3; color: var(--text-secondary); }
.acct-row-dot { flex: none; width: 6px; height: 6px; border-radius: 50%; background: var(--success-fg); }
.acct-row-login { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.acct-row-login .expired { color: var(--danger-fg); }
.acct-row-value { font-size: var(--font-xs); font-weight: 700; white-space: nowrap; }
.acct-row-value.ok { color: var(--success-fg); }
.acct-row-value.warn { color: var(--attention-fg); }
.acct-row-value.crit { color: var(--danger-fg); }
.acct-empty { margin: 12px 6px; font-size: var(--font-2xs); color: var(--text-secondary); }
.acct-add { width: 100%; }
.acct-add[aria-current] { border-color: var(--accent-fg); color: var(--text-primary); }
.acct-detail { min-width: 0; padding: 14px 16px; }
.acct-detail .cli-agent { margin-bottom: 0; }
/* Adding moved to the list: its panel offers the same action next to the others. */
.acct-detail .cli-btn.cli-agent-add { display: none; }
.acct-detail .cli-scope-select { display: none; }
@container (max-width: 620px) {
  .acct-md { grid-template-columns: minmax(0, 1fr); }
  .acct-list { max-height: 260px; border-right: none; border-bottom: 1px solid var(--border-muted); }
}
.cli-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 12px;
  margin-bottom: 14px;
}
.cli-head-text { flex: 1 1 16em; min-width: 0; }
.cli-refresh { flex: none; }
/* Edge cases fold away under the one-sentence summary. */
.cli-more { margin: 4px 0 0; font-size: 11.5px; color: var(--text-secondary); line-height: 1.5; }
.cli-more summary { width: fit-content; cursor: pointer; color: var(--accent-fg); }
.cli-more p { margin: 4px 0 0; max-width: 72ch; text-wrap: pretty; word-break: auto-phrase; }
/* Section headings share SettingsSection's small uppercase label. */
.cli-title { margin: 0 0 4px; font-size: var(--font-row-desc); font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-secondary); }
.cli-hint { margin: 0; font-size: 11.5px; color: var(--text-secondary); max-width: 72ch; line-height: 1.5; text-wrap: pretty; word-break: auto-phrase; }


.cli-agent { margin-bottom: 18px; }
.cli-agent-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  margin-bottom: 8px;
}
/* A provider names a group of account cards: the page's one section-label
   style (SettingsSection), not a third heading size. */
.cli-agent-name { font-size: var(--font-row-desc); font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-secondary); }
.cli-unsupported-group { padding-top: 12px; border-top: 1px solid var(--border-muted); }
.cli-unsupported { margin: 0 0 6px; font-size: var(--font-2xs); color: var(--text-secondary); }
.cli-unsupported-list { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px; }
.cli-unsupported-list li {
  font-size: var(--font-2xs);
  color: var(--text-primary);
  padding: 2px 8px;
  border: 1px solid var(--border-muted);
  border-radius: 999px;
  background: var(--bg-subtle);
}

.cli-card-grid {
  display: grid;
  /* One account per row, across the page's width: half-width cards left an
     empty column beside every vendor with a single account. */
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
}
.cli-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  /* Its quota rows fold by the card's own width (see .cli-card-bars). */
  container-type: inline-size;
  padding: 10px 12px;
  border: 1px solid var(--border-default);
  border-radius: 8px;
  background: var(--bg-subtle);
}
/* The account in use is marked by its neutral "Default" pill, not a blue
   ring: blue is reserved for selection, focus and the primary action. */
.cli-card.active {
  border-color: var(--border-strong);
}
/* The empty, inactive built-in Default: one line across the grid. */
.cli-card.cli-card-collapsed {
  grid-column: 1 / -1;
  flex-direction: row;
  align-items: center;
  padding: 6px 12px;
  border-style: dashed;
  background: transparent;
}
.cli-card-collapsed-text {
  flex: 1;
  min-width: 0;
  font-size: var(--font-xs);
  color: var(--text-secondary);
}
.cli-card-head { display: flex; align-items: center; gap: 8px; min-width: 0; }
.cli-card.order-over { box-shadow: inset 0 0 0 2px var(--accent-focus); }
.cli-card-order {
  flex-shrink: 0;
  cursor: grab;
  color: var(--text-muted);
  font-size: var(--font-xs);
  user-select: none;
}
.cli-card-order:hover { color: var(--text-secondary); }
.cli-card-av {
  flex-shrink: 0;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: var(--font-2xs);
  font-weight: 700;
  color: #fff;
}
.cli-card-av.default { background: var(--border-strong); }
/* Nobody signed in yet: an empty outlined slot, not a letter from the status text. */
.cli-card-av.pending { background: transparent; border: 1px dashed var(--border-strong); }
.cli-card-id {
  flex: 1;
  min-width: 0;
  font-size: var(--font-xs);
  font-weight: 600;
  color: var(--text-primary);
  /* Long localized names ("Ursprüngliche Anmeldung …") wrap to a second line
     instead of losing their ending to an ellipsis. */
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
  overflow-wrap: anywhere;
}
.cli-card-id.dim { font-weight: 400; color: var(--text-muted); }
.cli-card-rename-btn {
  flex-shrink: 0;
  visibility: hidden;
  padding: 1px 4px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--font-2xs);
  cursor: pointer;
}
.cli-card:hover .cli-card-rename-btn,
.cli-card-rename-btn:focus-visible {
  visibility: visible;
}
.cli-card-rename-btn:hover {
  color: var(--accent-fg);
  background: var(--bg-hover);
}
.cli-card-rename {
  flex: 1;
  min-width: 0;
  padding: 2px 6px;
  border: 1px solid var(--accent-fg);
  border-radius: 5px;
  background: var(--bg-elevated);
  color: var(--text-primary);
  font-size: var(--font-xs);
  font-family: inherit;
}
.cli-card-meta { font-size: var(--font-xs); color: var(--text-secondary); }
.cli-card-dup {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 3px 6px;
  font-size: var(--font-xs);
  line-height: 1.4;
  color: var(--attention-fg);
}
.cli-card-expiry {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
  font-size: var(--font-xs);
  line-height: 1.4;
  color: var(--attention-fg);
}
.cli-card-dup-flag {
  flex: none;
  font-size: var(--font-2xs);
  font-weight: 600;
  padding: 1px 5px;
  border-radius: 999px;
  color: var(--attention-fg);
  background: var(--attention-subtle, var(--bg-muted));
  border: 1px solid var(--attention-muted, var(--border-default));
}

.cli-card-big {
  font-size: var(--font-xl);
  font-weight: 700;
  line-height: 1.1;
  color: var(--text-primary);
}
.cli-card-big small {
  font-size: var(--font-xs);
  font-weight: 600;
  color: var(--text-secondary);
  margin-left: 4px;
}
.cli-card-big.warn { color: var(--attention-fg); }
.cli-card-big.crit { color: var(--danger-fg); }
.cli-card-big.stale { color: var(--text-secondary); }
/* Bars share one column so they line up whatever the text beside them says;
   a narrow pane moves that text under its bar. */
.cli-card-bars {
  display: grid;
  grid-template-columns: minmax(64px, 1fr) auto;
  align-items: center;
  gap: 2px 10px;
}
.cli-win { display: contents; }
.cli-win-name {
  grid-column: 1 / -1;
  margin-top: 4px;
  font-size: var(--font-xs);
  font-weight: 600;
  color: var(--text-secondary);
}
.cli-win-val {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0 8px;
  font-size: var(--font-xs);
  color: var(--text-muted);
}
.cli-win-pct { font-weight: 700; font-variant-numeric: tabular-nums; }
.cli-win-pct.ok { color: var(--success-fg); }
.cli-win-pct.warn { color: var(--attention-fg); }
.cli-win-pct.crit { color: var(--danger-fg); }
.cli-win-reset { font-variant-numeric: tabular-nums; }
.cli-win-reset.passed { color: var(--attention-fg); font-weight: 600; }
.cli-card-bars.stale .cli-mini-fill { opacity: 0.45; }
.cli-card-bars.stale .cli-win-pct { color: var(--text-secondary); }
@container (max-width: 440px) {
  .cli-card-bars { grid-template-columns: minmax(0, 1fr); }
}
.cli-mini-bar {
  height: 6px;
  border-radius: 999px;
  background: var(--bg-muted);
  overflow: hidden;
}
.cli-mini-fill { height: 100%; border-radius: 999px; background: var(--success-fg); }
.cli-mini-fill.warn { background: var(--attention-fg); }
.cli-mini-fill.crit { background: var(--danger-fg); }
.cli-card-foot { font-size: var(--font-xs); color: var(--text-muted); }
.cli-card-cache {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 8px;
  padding: 6px 8px;
  border: 1px solid var(--attention-muted, var(--border-default));
  border-radius: 6px;
  background: var(--attention-subtle, var(--bg-muted));
  font-size: var(--font-xs);
  line-height: 1.45;
  color: var(--attention-fg);
}
.cli-card-cache-title { font-weight: 600; }
.cli-card-refresh { font-size: var(--font-xs); color: var(--text-muted); }
/* A read is in flight — the only line on the card that is about right now,
   so it must not read as quietly as the historical ones around it. */
.cli-card-refresh.pending { color: var(--accent-fg); font-weight: 600; }
/* The backend's own sentence; cards are narrow, so let it wrap instead of
   clipping the half that names the failure. */
.cli-card-reason {
  font-size: var(--font-xs);
  color: var(--text-muted);
  overflow-wrap: anywhere;
}
.cli-card-expired { font-size: var(--font-2xs); font-weight: 600; color: var(--danger-fg); }
.cli-card-none { display: flex; flex-direction: column; gap: 2px; }

.cli-card-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: auto;
}
.cli-confirm-text { font-size: var(--font-2xs); color: var(--text-secondary); }
.cli-badge {
  flex-shrink: 0;
  font-size: var(--font-xs);
  font-weight: 600;
  color: var(--text-primary);
  background: var(--bg-muted);
  border: 1px solid var(--border-default);
  border-radius: 999px;
  padding: 1px 8px;
}

.cli-btn {
  white-space: nowrap;
  border-radius: 5px;
  font-size: var(--font-xs);
  padding: 5px 10px;
  cursor: pointer;
  border: 1px solid var(--border-default);
  background: transparent;
  color: var(--text-primary);
}
/* Small in type, not in reach: Refresh Quota, Sign In and the rest keep a
   28px target. */
.cli-btn.sm { display: inline-flex; align-items: center; justify-content: center; min-height: var(--control-h-md); font-size: var(--font-2xs); padding: 3px 8px; }
.cli-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.cli-btn.primary {
  background: var(--accent-emphasis);
  border-color: var(--accent-emphasis);
  color: var(--text-on-emphasis);
}
.cli-btn.primary:hover:not(:disabled) { background: var(--accent-fg); border-color: var(--accent-fg); }
.cli-btn.ghost { background: transparent; color: var(--text-secondary); }
.cli-btn.ghost:hover:not(:disabled) { border-color: var(--border-strong); color: var(--text-primary); }
.cli-btn.danger {
  background: var(--danger-emphasis, var(--danger-fg));
  border-color: var(--danger-emphasis, var(--danger-fg));
  color: var(--text-on-emphasis);
}
</style>
