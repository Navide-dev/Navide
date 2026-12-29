<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useWelcomeTour } from '../composables/useWelcomeTour'
import {
  absentSessionNote,
  accountUsageFor,
  formatRemaining,
  formatResetAbsolute,
  formatResetCountdown,
  exhaustedWindow,
  isExhausted,
  refreshUsage,
  remainingPercent,
  remainingTier,
  TRANSLATED_REFRESH_STATUSES,
  usageFor,
  type UsageSnapshot,
  type UsageWindow
} from '../composables/useUsage'
import {
  cliAccountDirActionsKey,
  cliAccountSwitchKey,
  type useCliProfiles,
} from '../composables/useCliProfiles'
import { accountFollowKey, accountPinKey } from '../lib/accountFollowPanes'
import { DEFAULT_SLOT_ID, FOLLOW_SWITCH_AGENT } from '../lib/accountFollowSwitch'
import {
  DEFAULT_PROFILE_ID,
  accountChipLabel,
  accountLabel as resolveAccountLabel,
} from '../lib/accountLabel'
import { useQuotaFailover, type FailoverMode } from '../composables/useQuotaFailover'
import { isApiKeyProfile, keyRunsPerPane } from './accounts/apiKeyAccount'
import { useQueuedAccountSwitches } from '../composables/useQueuedAccountSwitches'
import { useNotify } from '@navide/plugin-ui/foundation'
import { executeCommand } from '@navide/plugin-ui/shared'
import { i18n } from '@navide/plugin-ui/foundation'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { accountResetLine, windowResetLine } from '../lib/usageResetText'
import { loginDaysLeft } from '../lib/identityNotices'

// Compact remaining-quota badge for a CLI pane header. Renders nothing when
// the agent has no usage provider or nothing was fetched yet; shows ⚠ when
// the CLI's stored credentials are expired. Hover opens a fixed-position
// detail popover (teleported to body so the pane header can't clip it).

const props = defineProps<{
  agentKey: string
  cliProfiles: ReturnType<typeof useCliProfiles>
  /** The pane this badge sits on, and the account it was started on. */
  paneId?: string
  paneProfileId?: string
  /** The account this pane's CLI runs on: an API key has no quota to show. */
  paneAccountId?: string
  /** This pane's follow flag, when the window offers it (scheme A). */
  paneFollow?: 'follow' | 'fixed'
}>()

const emit = defineEmits<{
  /** Flip this pane's follow flag; App.vue owns it. */
  (e: 'toggle-pane-follow'): void
}>()

// A pane started on an account that signed in inside its own config dir runs
// on that account, whatever the live credential is — so its badge shows that
// account and that account's figure. Every other pane runs on the live
// credential and keeps the badge it always had.
const paneDirProfileId = computed(() => {
  const id = props.paneProfileId ?? ''
  return props.cliProfiles.accountDirFor?.(props.agentKey, id)?.signedIn ? id : ''
})

const paneKey = computed(() => {
  // A codex pane has no follow flag, so no paneAccountId: paneProfileId is the account it runs on.
  const id = props.paneAccountId || (props.agentKey === 'codex' ? props.paneProfileId : '')
  const profile = id ? props.cliProfiles.findProfile(id) : undefined
  return isApiKeyProfile(profile) ? profile : undefined
})

const snap = computed<UsageSnapshot | undefined>(() =>
  paneKey.value
    ? { provider: props.agentKey, status: 'ok', planType: null, windows: [], fetchedAt: '', error: null }
    : paneDirProfileId.value
      ? accountUsageFor(props.agentKey, paneDirProfileId.value)
      : usageFor(props.agentKey)
)
const remaining = computed(() => remainingPercent(snap.value))
const sessionNote = computed(() => absentSessionNote(snap.value))
const tier = computed(() => (remaining.value === null ? 'ok' : remainingTier(remaining.value)))
const expired = computed(() => snap.value?.status === 'expired')
// No general quota left at all. Distinct from the red "<15% left" tier on
// purpose: 0.4% still runs, this does not, and both used to print the same
// red figure. Carries the spent window so the badge can say when it returns.
const exhausted = computed(() => isExhausted(snap.value))
const exhaustedReset = computed(() => {
  const w = exhaustedWindow(snap.value)
  return w ? formatResetCountdown(w.resetsAt) : ''
})
const cached = computed(() => snap.value?.stale === true)
// The account just changed and its figure is being read right now. Reading
// Claude's panel boots a whole CLI, so this state can last the better part of
// a minute — without saying so, the badge looks like the switch did nothing.
const pending = computed(() => snap.value?.refreshPending === true)
// Why the last read failed, verbatim from the backend. `refreshStatus` alone
// collapses every failure into one word ("unavailable"), which reads as "the
// account is broken" when it is usually the CLI probe timing out on a loaded
// machine. The snapshot has carried the real sentence all along; this shows it.
// While a read is in flight the error is the previous read's, so it stays on
// screen labelled as the last failure rather than vanishing.
const refreshError = computed(() => (unverified.value ? '' : (snap.value?.error ?? '')))
// How long the in-flight read has been running: "up to 3 minutes" with no clock
// cannot tell a slow read from a stuck one.
const nowMs = ref(Date.now())
let readingClock: ReturnType<typeof setInterval> | null = null
watch(
  pending,
  (on) => {
    if (readingClock) clearInterval(readingClock)
    readingClock = null
    if (!on) return
    nowMs.value = Date.now()
    readingClock = setInterval(() => (nowMs.value = Date.now()), 1000)
  },
  { immediate: true }
)
onBeforeUnmount(() => {
  if (readingClock) clearInterval(readingClock)
})
const readingFor = computed(() => {
  const since = Date.parse(snap.value?.refreshPendingSince ?? '')
  if (!pending.value || !Number.isFinite(since)) return ''
  const s = Math.max(0, Math.floor((nowMs.value - since) / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
})
// Claude's quota needs its CLI; without the binary there is nothing to read and
// no cached figure to fall back to either, so the badge would render nothing at
// all and the one actionable failure would be invisible.
const cliMissing = computed(
  () => snap.value?.status === 'cli-missing' || snap.value?.refreshStatus === 'cli-missing'
)
// Never read because no pane has verified the vendor's credential store yet.
// Not a failure — the backend stops polling until a pane is opened — so it
// says what to do instead of showing the backend's sentence as an error.
const unverified = computed(() => snap.value?.status === 'unverified')
// `pending` belongs here: switching onto an account with no reading of its own
// leaves a snapshot with no percent, no staleness and no error, which would
// unmount the badge outright — vanishing mid-switch is the very "did that do
// anything?" reading the pending state exists to prevent.
const visible = computed(
  () =>
    !!paneKey.value ||
    remaining.value !== null ||
    expired.value ||
    cached.value ||
    cliMissing.value ||
    unverified.value ||
    pending.value
)

// ── Account section of the badge ────────────────────────────────────────────
// Which account the figure belongs to: the vendor's current default, the same
// slot the number is read for (see accountUsageFor above). A pane that is
// still running on the account it was started with is NOT reflected here —
// that needs the backend's per-pane profileId, which the renderer has no
// access to yet.
const chipProfileId = computed(
  () =>
    paneKey.value?.id ||
    paneDirProfileId.value ||
    (props.cliProfiles.defaultProfileId(props.agentKey) ?? DEFAULT_PROFILE_ID)
)
const chipSlot = computed(() => (chipProfileId.value === DEFAULT_PROFILE_ID ? null : chipProfileId.value))
// This account's sign-in ends soon (identity notice): a dot on the badge and a line in the popover.
const loginEndsDays = computed(() => loginDaysLeft(props.agentKey, chipProfileId.value))
const chipAlias = computed(() => props.cliProfiles.aliasFor?.(props.agentKey, chipSlot.value) ?? '')
const chipEmail = computed(
  () => props.cliProfiles.identityFor(props.agentKey, chipSlot.value)?.email ?? ''
)
const chipLabel = computed(() =>
  paneKey.value
    ? paneKey.value.name || t('usage.api-key-chip')
    : accountChipLabel(props.cliProfiles, props.agentKey, chipProfileId.value, t)
)
// Hidden when it would carry no information: no alias, no email and no second
// account to tell this one apart from — the badge is then exactly the number
// pill it has always been.
const showName = computed(
  () => !!(chipAlias.value || chipEmail.value || props.cliProfiles.hasProfiles(props.agentKey))
)
// The header truncates; the whole address (and the alias it hides behind)
// belongs in the tooltip.
const chipTooltip = computed(() => {
  const parts = [chipAlias.value, chipEmail.value].filter(Boolean)
  return t('usage.account-tooltip', { account: parts.length ? parts.join(' · ') : chipLabel.value })
})
const chipInitial = computed(() => avatarInitial(chipLabel.value))

// The figure itself, as text: one place for it so the name section can wrap it
// without the markup being written twice (and so a badge with no name section
// keeps exactly the DOM it had before).
const badgeText = computed(() => {
  if (exhausted.value) return t('usage.exhausted-short')
  if (remaining.value !== null) return formatRemaining(remaining.value)
  if (pending.value && !expired.value && !cliMissing.value) return t('usage.reading-short')
  return '⚠'
})
// Mid-switch the figure still belongs to the PREVIOUS account, so the caveat
// travels with the number, not with the name.
const badgeSmall = computed(() => {
  if (!exhausted.value && remaining.value === null) return ''
  if (pending.value) return t('usage.reading-short')
  if (cached.value) return t('usage.cached-short')
  return ''
})

// Account-switch block: only shown when this agent has ≥1 extra profile.
const canSwitch = computed(() => props.cliProfiles.hasProfiles(props.agentKey))
// In the user's account order (Accounts settings); the Default row keeps its
// own place at the top of the list.
const switchProfiles = computed(() => {
  const profiles = props.cliProfiles.profilesForAgent(props.agentKey)
  const order = props.cliProfiles.orderedSlotIds?.(props.agentKey)
  if (!order) return profiles
  return order.flatMap((id) => profiles.filter((p) => p.id === id))
})
// The account NEW panes start on — the pane default when one is chosen, else
// the live credential's owner. The tick marks this; with no account dirs it
// is exactly the active account it always was. Under scheme A (liveMode) a row
// swaps the live credential, so the tick is the live account.
const activeProfileId = computed(() =>
  liveMode.value
    ? (props.cliProfiles.defaultProfileId(props.agentKey) ?? '')
    : (props.cliProfiles.newPaneProfileId?.(props.agentKey) ??
      props.cliProfiles.defaultProfileId(props.agentKey) ??
      '')
)
// Some account runs on its own config dir: the list then chooses the account
// for new panes rather than switching every pane, and says so.
const anyAccountDir = computed(() =>
  switchProfiles.value.some((p) => props.cliProfiles.accountDirFor?.(props.agentKey, p.id)?.signedIn)
)
// Prompt the account list when the quota is low OR gone. Exhausted is the
// stronger case: switching is the only thing that gets work moving again, and
// nothing here does it automatically — a swap exchanges live keychain
// credentials for every pane, which is not a background decision.
const critSwitch = computed(() => tier.value === 'crit' || exhausted.value)

const open = ref(false)
const popStyle = ref<{ top: string; left: string }>({ top: '0px', left: '0px' })
const badgeRef = ref<HTMLElement | null>(null)
const popRef = ref<HTMLElement | null>(null)
let openTimer: ReturnType<typeof setTimeout> | null = null
let closeTimer: ReturnType<typeof setTimeout> | null = null

const POP_WIDTH = 260
const POP_GAP = 6
const VIEWPORT_MARGIN = 8

function onEnter(): void {
  if (closeTimer) {
    clearTimeout(closeTimer)
    closeTimer = null
  }
  if (open.value || openTimer) return
  openTimer = setTimeout(() => {
    openTimer = null
    const rect = badgeRef.value?.getBoundingClientRect()
    if (rect) {
      const left = Math.max(
        VIEWPORT_MARGIN,
        Math.min(rect.left, window.innerWidth - POP_WIDTH - VIEWPORT_MARGIN)
      )
      popStyle.value = { top: `${rect.bottom + POP_GAP}px`, left: `${left}px` }
    }
    open.value = true
    // The first-run tour's quota card waits for exactly this.
    useWelcomeTour().notify('usage')
    void nextTick(flipIfOffscreen)
  }, 150)
}

// The popover's real box only exists once it has rendered, so the placement
// above is provisional in both axes.
//
// Height: a badge low in the window would push the panel past the bottom edge,
// where it covers whatever sits there and can no longer be scrolled to. Flip it
// above the badge in that case.
//
// Width: POP_WIDTH is only the CSS `width`, and the renderer has no global
// border-box reset, so padding and border make the panel wider than that. A
// badge near the right edge therefore lands a panel that spills past the window
// and gets clipped by it. Re-clamp against the measured width.
function flipIfOffscreen(): void {
  const rect = badgeRef.value?.getBoundingClientRect()
  const height = popRef.value?.offsetHeight ?? 0
  const width = popRef.value?.offsetWidth ?? 0
  if (!rect || height === 0) return
  const next = { ...popStyle.value }
  if (width > 0) {
    next.left = `${Math.max(
      VIEWPORT_MARGIN,
      Math.min(rect.left, window.innerWidth - width - VIEWPORT_MARGIN)
    )}px`
  }
  if (rect.bottom + POP_GAP + height > window.innerHeight - VIEWPORT_MARGIN) {
    next.top = `${Math.max(VIEWPORT_MARGIN, rect.top - POP_GAP - height)}px`
  }
  popStyle.value = next
}

function onLeave(): void {
  // A half-typed name must not vanish because the pointer drifted off.
  if (renamingId.value !== null) return
  if (openTimer) {
    clearTimeout(openTimer)
    openTimer = null
  }
  // Short grace so the cursor can travel from badge into the popover.
  closeTimer = setTimeout(() => {
    closeTimer = null
    open.value = false
  }, 120)
}

function closePop(): void {
  if (openTimer) {
    clearTimeout(openTimer)
    openTimer = null
  }
  if (closeTimer) {
    clearTimeout(closeTimer)
    closeTimer = null
  }
  open.value = false
}

// Hover alone is not enough to dismiss this panel. It is teleported to <body>
// at a fixed position, so any missed mouseleave — the window losing focus, the
// snapshot re-rendering the node out from under the cursor — strands a 260px
// panel over the UI with nothing underneath it clickable. Esc and a click
// anywhere outside are the explicit escape hatches; blur covers the stranded
// case. Listeners are attached only while open (capture phase, so a stopped
// click deeper in the tree still dismisses).
function onDocKeydown(e: KeyboardEvent): void {
  // While a row is being renamed, Esc belongs to that field: it cancels the
  // edit and leaves the panel open. This listener runs in the capture phase,
  // ahead of the field's own handler, so a stop there cannot shield it.
  if (e.key === 'Escape' && renamingId.value === null) closePop()
}

function onDocPointerDown(e: Event): void {
  const target = e.target as Node | null
  if (target && (popRef.value?.contains(target) || badgeRef.value?.contains(target))) return
  closePop()
}

function detachDismissListeners(): void {
  document.removeEventListener('keydown', onDocKeydown, true)
  document.removeEventListener('pointerdown', onDocPointerDown, true)
  window.removeEventListener('blur', closePop)
}

watch(open, (isOpen) => {
  if (isOpen) {
    document.addEventListener('keydown', onDocKeydown, true)
    document.addEventListener('pointerdown', onDocPointerDown, true)
    window.addEventListener('blur', closePop)
  } else {
    detachDismissListeners()
  }
})

const { alert: notifyAlert } = useNotify()
const t = i18n.global.t

// ── What happens when this account runs out ─────────────────────────────────
// The failover policy lived only on Settings ▸ General, and the rows below
// ("Quota low — switch account", "Make All Follow") read like it while being
// manual. Spread over the popover (plan 0-2-42_eb5049, placement B): the mode
// beside the title (the same backend policy Settings writes), "next" on the
// account an automatic switch would pick, "queued" on the account a parked
// switch will leave, and a foot line with the queue and the switch log.
const quotaFailover = useQuotaFailover()
const FAILOVER_MODES: readonly FailoverMode[] = ['off', 'notify', 'auto']
const failoverMode = computed<FailoverMode | null>(() => quotaFailover.state.value?.policy.mode ?? null)
const showFailover = computed(() => {
  const cap = quotaFailover.capabilityFor(props.agentKey)
  return !!(failoverMode.value && cap?.supported && cap.hasSlots && props.cliProfiles.hasProfiles(props.agentKey))
})
/** Profile id of the next account ('' = the built-in Default), or null. */
const failoverNextId = ref<string | null>(null)
/** Profile ids of rows holding the account already in use ('' = Default). */
const failoverSameIds = ref<ReadonlySet<string>>(new Set())
const failoverBusy = ref(false)
const rowIdOf = (slotId: string): string => (slotId === DEFAULT_SLOT_ID ? '' : slotId)
async function loadFailoverNext(): Promise<void> {
  const list = await quotaFailover.previewCandidates(props.agentKey)
  const next = list?.find((c) => c.excluded === null)
  failoverNextId.value = next ? rowIdOf(next.slotId) : null
  failoverSameIds.value = new Set((list ?? []).filter((c) => c.excluded === 'same-account').map((c) => rowIdOf(c.slotId)))
}
const failoverModeTitle = computed(() => {
  if (failoverMode.value === 'notify') return t('usage.auto-switch-notify-only')
  if (failoverMode.value === 'off') return t('usage.auto-switch-off-only')
  return ''
})
function isFailoverNext(profileId: string): boolean {
  return showFailover.value && failoverMode.value !== 'off' && failoverNextId.value === profileId && activeProfileId.value !== profileId
}
function isFailoverSame(profileId: string): boolean {
  return showFailover.value && failoverMode.value !== 'off' && failoverSameIds.value.has(profileId) && activeProfileId.value !== profileId
}
// A switch parked behind busy panes: the CLI-wide one, or this pane's own.
const queuedSwitches = useQueuedAccountSwitches()
const queuedHere = computed(() =>
  queuedSwitches.queued.value.find((j) =>
    j.paneName ? !!props.paneId && j.key === `pane:${props.paneId}` : j.agentKey === props.agentKey,
  ) ?? null,
)
watch(open, (isOpen) => {
  if (isOpen && showFailover.value && failoverMode.value !== 'off') void loadFailoverNext()
})
// A reorder in another window moves the next account while this one is open.
watch(
  () => props.cliProfiles.slotOrder?.value[props.agentKey],
  () => {
    if (open.value && showFailover.value && failoverMode.value !== 'off') void loadFailoverNext()
  },
)
async function onFailoverModeChange(raw: string): Promise<void> {
  if (!(FAILOVER_MODES as readonly string[]).includes(raw) || failoverBusy.value) return
  failoverBusy.value = true
  try {
    await quotaFailover.setPolicy(raw as FailoverMode)
  } finally {
    failoverBusy.value = false
  }
  if (raw !== 'off' && failoverNextId.value === null) void loadFailoverNext()
}
function openSwitchLog(): void {
  open.value = false
  executeCommand('workbench.action.openSettingsAccounts', { section: 'account-switch-log' })
}

// Main window provides the quiescence-aware switch (confirm + force + pane
// restart). Other windows fall back to plain setDefault, whose expected
// refusals carry a ready message and surface as the alert below.
const switchAccount = inject(cliAccountSwitchKey, null)

// The swap round-trips to the backend (30s timeout) and may stop for a confirm
// dialog, so the row that was clicked stays marked until it settles — without
// it the popover looks inert and a second click starts a competing switch.
const switching = ref<string | null>(null)

async function selectProfile(id: string): Promise<void> {
  if (id === activeProfileId.value) return
  if (switching.value !== null) return
  const target = id || null
  switching.value = id
  try {
    // An account with its own config dir is simply chosen for new panes:
    // nothing is swapped and no running pane changes account. Not under
    // scheme A, where every row swaps the live credential.
    if (!liveMode.value && accountDirSignedIn(id)) {
      const chosen = await props.cliProfiles.setPaneDefault(props.agentKey, id)
      if (!chosen.ok && chosen.message) {
        void notifyAlert(chosen.message, { title: t('cli-account.switch-title') })
      }
      return
    }
    // Any other account goes through the live-credential switch, as before;
    // new panes then follow it again.
    if (props.cliProfiles.paneDefaults?.value?.[props.agentKey]) {
      const cleared = await props.cliProfiles.setPaneDefault(props.agentKey, null)
      if (!cleared.ok) {
        if (cleared.message) void notifyAlert(cleared.message, { title: t('cli-account.switch-title') })
        return
      }
      if ((props.cliProfiles.defaultProfileId(props.agentKey) ?? '') === id) return
    }
    const res = switchAccount
      ? await switchAccount(props.agentKey, target)
      : await props.cliProfiles.setDefault(props.agentKey, target)
    if (!res.ok) {
      if (res.message) void notifyAlert(res.message, { title: t('cli-account.switch-title') })
      return
    }
    // Re-poll so the badge reflects the newly active account's quota promptly.
    refreshUsage()
  } finally {
    switching.value = null
  }
}

// ── Accounts with their own config dir ──────────────────────────────────────
const dirActions = inject(cliAccountDirActionsKey, null)

function accountDirSignedIn(profileId: string): boolean {
  return !!props.cliProfiles.accountDirFor?.(props.agentKey, profileId)?.signedIn
}

// "Continue on this account": offered for an account this pane is not on,
// once that account can run on its own config dir.
function canContinueWith(profileId: string): boolean {
  return (
    !!dirActions &&
    !!props.paneId &&
    accountDirSignedIn(profileId) &&
    profileId !== (paneDirProfileId.value || props.paneProfileId)
  )
}

// A claude account that has not signed in inside its own config dir yet still
// runs on the swapped live credential. Say so on its row and offer the
// sign-in; nothing about the old login is removed.
function needsDirSignIn(profileId: string): boolean {
  return !!dirActions && props.agentKey === 'claude' && !accountDirSignedIn(profileId)
}

function continueWith(profileId: string): void {
  if (!dirActions || !props.paneId) return
  closePop()
  void dirActions.continueWith(props.paneId, profileId)
}

function signInDir(profileId: string): void {
  if (!dirActions) return
  closePop()
  dirActions.signIn(props.agentKey, profileId)
}

// ── The list chooses the default account (plan_8debb8, scheme B) ───────────
// In the main window, once some claude account runs on its own config dir, a
// row only chooses the default account: new panes start on it and the panes
// marked "follow" move to it; every other pane stays where it is. Nothing
// here swaps the live credential. Elsewhere — no follow actions, no account
// dir, another CLI — the list is exactly what it was.
const follow = inject(accountFollowKey, null)
const followMode = computed(
  () =>
    !!follow &&
    !pins &&
    !!dirActions &&
    props.agentKey === FOLLOW_SWITCH_AGENT &&
    anyAccountDir.value
)
const liveProfileId = computed(() => props.cliProfiles.defaultProfileId(props.agentKey) ?? '')

// An account a pane can run on without swapping the live credential: the
// live one, or one signed in inside its own config dir.
function landable(profileId: string): boolean {
  return profileId === liveProfileId.value || accountDirSignedIn(profileId)
}

// What a row that cannot be chosen yet says instead of its figure.
function needText(profileId: string): string {
  if (!followMode.value || landable(profileId)) return ''
  return t(profileId === '' ? 'account-follow.default-needs-switch' : 'account-follow.needs-dir-sign-in')
}

async function chooseDefault(id: string): Promise<void> {
  if (!follow || switching.value !== null) return
  // Not landable: its row is the way to make it so — the sign-in, or for the
  // built-in Default the account settings, where the live switch lives.
  if (!landable(id)) {
    if (id === '') openAccountSettings()
    else signInDir(id)
    return
  }
  switching.value = id
  try {
    const target = id || DEFAULT_SLOT_ID
    // Asks first when a following pane is mid-turn; null = cancelled.
    const ids = await follow.plan(target)
    if (ids === null) return
    // The live account is the default with no pane default set.
    const paneDefault = accountDirSignedIn(id) ? id : null
    if ((props.cliProfiles.paneDefaults?.value?.[props.agentKey] || null) !== paneDefault) {
      const chosen = await props.cliProfiles.setPaneDefault(props.agentKey, paneDefault)
      if (!chosen.ok) {
        if (chosen.message) void notifyAlert(chosen.message, { title: t('cli-account.switch-title') })
        return
      }
    }
    if (ids.length > 0) void follow.move(ids, target)
  } finally {
    switching.value = null
  }
}

// A per-pane API key account has no login to swap in, so its row never goes
// through a switch: the row chooses it for new panes, and its side button
// reopens this pane on it.
function isPaneKey(id: string): boolean {
  return !!id && keyRunsPerPane(props.cliProfiles.apiKeyAgents?.value, props.agentKey) && isApiKeyProfile(props.cliProfiles.findProfile(id))
}
function keyIsNewPaneDefault(id: string): boolean {
  return isPaneKey(id) && props.cliProfiles.paneDefaults?.value?.[props.agentKey] === id
}
function canReopenOnKey(id: string): boolean {
  return isPaneKey(id) && !!dirActions && !!props.paneId && props.paneProfileId !== id
}
async function useKeyForNewPanes(id: string): Promise<void> {
  // Sent for the one in use too: automatic switching may have chosen it, and
  // pressing it makes it the user's own choice.
  if (switching.value !== null) return
  switching.value = id
  try {
    const chosen = await props.cliProfiles.setPaneDefault(props.agentKey, id)
    if (!chosen.ok && chosen.message) void notifyAlert(chosen.message, { title: t('cli-account.switch-title') })
  } finally {
    switching.value = null
  }
}

function onRowClick(id: string): void {
  if (isPaneKey(id)) return void useKeyForNewPanes(id)
  if (paneOnlyMode.value) return moveThisPane(id)
  void (followMode.value ? chooseDefault(id) : selectProfile(id))
}

// ── Scheme A (plan claude_f1bf4b): a row swaps the live credential ─────────
// The main window lends the pin actions. Once some claude account runs on its
// own config dir, every row goes through the live switch (selectProfile), as
// it did up to v0.2.15: following panes move on their next turn, nothing
// restarts, no second sign-in. Panes fixed to a dir stay; the list says how
// many and offers to make them all follow — only when that button is clicked.
// Takes precedence over scheme B (followMode). With no account dir, or in
// another window, the list is exactly what it was.
const pins = inject(accountPinKey, null)
const liveMode = computed(
  () => !!pins && !!dirActions && props.agentKey === FOLLOW_SWITCH_AGENT && anyAccountDir.value
)

function unpinAll(): void {
  if (!pins) return
  closePop()
  void pins.unpinAll()
}

// A pane with "follow account switch" off: a row moves only this pane, into
// that account's own dir (reopened once, its conversation resumed). The live
// credential, the default and every other pane stay as they are. An account
// with no dir login yet starts that sign-in instead; the built-in Default has
// no dir, so it is refused.
const paneOnlyMode = computed(() => liveMode.value && props.paneFollow === 'fixed' && !!props.paneId)
// The list swaps the live claude login (not a new-pane choice, not this pane
// alone, not the follow prompt): the case the per-account folder guidance is for.
const swapsLiveLogin = computed(
  () =>
    props.agentKey === FOLLOW_SWITCH_AGENT &&
    !followMode.value &&
    !paneOnlyMode.value &&
    !(anyAccountDir.value && !liveMode.value)
)

function moveThisPane(id: string): void {
  if (!pins || !props.paneId || switching.value !== null) return
  if (id === paneDirProfileId.value) return
  if (id === '') {
    void notifyAlert(t('account-follow.pin-default-refused'), { title: t('cli-account.switch-title') })
    return
  }
  if (!accountDirSignedIn(id)) return signInDir(id)
  closePop()
  void pins.movePane(props.paneId, id)
}

// ── Renaming an account from the list ───────────────────────────────────────
// The row id being edited ('' = the built-in Default), or null when no row is.
// The field holds the ALIAS only: empty clears it and the row falls back to
// the email or the generated name.
const renamingId = ref<string | null>(null)
const renameDraft = ref('')
const renameInput = ref<HTMLInputElement | null>(null)
// Esc must not be undone by the blur it causes; this says the edit is over.
let renameAborted = false
// Enter followed by the blur it can cause must not send the name twice.
let renameSaving = false

/** Template ref set from inside a v-for, where a plain `ref` would collect an
 *  array; only one row is ever in edit mode, so the last one set is it. */
function setRenameInput(el: unknown): void {
  renameInput.value = (el as HTMLInputElement | null) ?? null
}

function startRename(id: string): void {
  renamingId.value = id
  renameDraft.value = props.cliProfiles.aliasFor?.(props.agentKey, id || null) ?? ''
  renameAborted = false
  void nextTick(() => {
    renameInput.value?.focus()
    renameInput.value?.select()
  })
}

function cancelRename(): void {
  renameAborted = true
  renamingId.value = null
}

async function commitRename(): Promise<void> {
  if (renameAborted || renameSaving || renamingId.value === null) return
  const id = renamingId.value
  const name = renameDraft.value.trim()
  renameSaving = true
  try {
    // The Default slot has no profile record, so its successful reply is a
    // null profile too; the composable's error is what tells a failure.
    const saved = await props.cliProfiles.rename(id || DEFAULT_PROFILE_ID, name, props.agentKey)
    if (!saved && props.cliProfiles.error.value) {
      // Keep the field and the draft so the user can fix it and retry.
      void notifyAlert(props.cliProfiles.error.value, { title: t('usage.rename-account') })
      return
    }
    if (renamingId.value === id) renamingId.value = null
  } finally {
    renameSaving = false
  }
}

// Two rows the user gave the same name still need telling apart, so a named
// row also shows the email it stands for. Rows without an alias already read
// as their email and get no second line.
function rowEmail(profileId: string | null): string {
  if (!props.cliProfiles.aliasFor?.(props.agentKey, profileId)) return ''
  return props.cliProfiles.identityFor(props.agentKey, profileId)?.email ?? ''
}

// Rows read the same way the header chip does — alias, then the signed-in
// email, then the generated name — so one account is one name everywhere.
function rowLabel(profileId: string | null, defaultLabel?: string): string {
  return resolveAccountLabel(props.cliProfiles, props.agentKey, profileId ?? DEFAULT_PROFILE_ID, t, {
    defaultLabel,
  })
}

// Jump straight to Settings › Accounts (CLI account manager) so a new account
// can be added. Close the popover first — the modal opens on top of it.
function openAccountSettings(): void {
  open.value = false
  executeCommand('workbench.action.openSettingsAccounts')
}

onBeforeUnmount(() => {
  if (openTimer) clearTimeout(openTimer)
  if (closeTimer) clearTimeout(closeTimer)
  detachDismissListeners()
})

function rowRemaining(w: UsageWindow): string {
  return formatRemaining(Math.max(0, Math.min(100, 100 - w.usedPercent)))
}

function rowBarWidth(w: UsageWindow): string {
  return `${Math.max(0, Math.min(100, 100 - w.usedPercent))}%`
}

function rowTier(w: UsageWindow): 'ok' | 'warn' | 'crit' {
  return remainingTier(Math.max(0, Math.min(100, 100 - w.usedPercent)))
}

function rowReset(w: UsageWindow): string {
  const countdown = formatResetCountdown(w.resetsAt)
  if (!countdown) return ''
  return `${countdown} · ${formatResetAbsolute(w.resetsAt)}`
}

const tr = (key: string, params?: Record<string, unknown>): string => t(key, params ?? {})
const te = (key: string): boolean => i18n.global.te(key)
const uiLocale = (): string => String(i18n.global.locale.value)

// The row's reset in words: date, weekday, time and city. The countdown the
// row used to print stays on hover.
function rowResetLine(w: UsageWindow): string {
  return windowResetLine(w, tr, te, uiLocale())
}

// When each account in the switch list resets, or comes back once used up.
function acctReset(profileId: string | null): ReturnType<typeof accountResetLine> {
  return accountResetLine(accountUsageFor(props.agentKey, profileId), acctSignedOut(profileId), tr, te, uiLocale())
}

function refreshStatusLabel(status: string | undefined): string {
  if (!status) return ''
  return TRANSLATED_REFRESH_STATUSES.has(status) ? t(`usage.refresh-status-${status}`) : status
}

// Per-account avatar: first character over a deterministic color picked from
// the profile id, so the same account always gets the same tint.
const AVATAR_COLORS = ['#1f6feb', '#8957e5', '#2da44e', '#bc4c00', '#bf3989', '#1b7c83', '#9e6a03']

function avatarColor(key: string): string {
  let h = 0
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0
  return AVATAR_COLORS[h % AVATAR_COLORS.length]
}

function avatarInitial(label: string): string {
  const t = label.trim()
  return t ? t.charAt(0).toUpperCase() : '?'
}

// Per-account remaining quota, shown as a plain number on each switch row.
// Empty when that slot has no fetched snapshot (e.g. never signed in).
function acctPct(profileId: string | null): string {
  const r = remainingPercent(accountUsageFor(props.agentKey, profileId))
  return r === null ? '' : formatRemaining(r)
}

function acctTier(profileId: string | null): 'ok' | 'warn' | 'crit' {
  const r = remainingPercent(accountUsageFor(props.agentKey, profileId))
  return r === null ? 'ok' : remainingTier(r)
}

// A row whose slot could not be polled falls back to the last good numbers,
// which may be hours or days old. Mark it rather than let a dead snapshot pass
// for a live reading.
function acctStale(profileId: string | null): boolean {
  return accountUsageFor(props.agentKey, profileId)?.stale === true
}

// A row can be mid-read with no percent at all (an account that has never been
// measured). Without its own branch that row renders blank, so the wait is
// invisible on the surface the switch was made from.
function acctPending(profileId: string | null): boolean {
  return accountUsageFor(props.agentKey, profileId)?.refreshPending === true
}

// An account with no stored credentials keeps whatever quota was last cached
// for it, so the row would advertise a number for something that cannot run.
// Say it is signed out instead — switching to it starts a sign-in, not work.
function acctSignedOut(profileId: string | null): boolean {
  return props.cliProfiles.identityFor(props.agentKey, profileId)?.signedIn === false
}

function acctTitle(profileId: string | null): string {
  const s = accountUsageFor(props.agentKey, profileId)
  // A read in flight outranks the age of what is on screen: it is the reason
  // the number has not moved yet.
  if (s?.refreshPending === true) return t('usage.reading-tooltip')
  if (s?.stale !== true) return ''
  return t('usage.cached-account-tooltip', {
    time: formatResetAbsolute(s.lastSuccessAt ?? s.fetchedAt),
  })
}
</script>

<template>
  <span
    v-if="visible"
    ref="badgeRef"
    class="usage-badge"
    :class="[
      showName ? 'has-name' : tier,
      { cached, pending, exhausted: exhausted && !showName }
    ]"
    :title="
      open || paneKey
        ? ''
        : exhausted
          ? $t(
            exhaustedReset ? 'usage.exhausted-tooltip' : 'usage.exhausted-tooltip-no-reset',
            { time: exhaustedReset }
          )
          : $t(
            pending
              ? 'usage.reading-tooltip'
              : expired
                ? 'usage.expired-tooltip'
                : cliMissing
                  ? 'usage.cli-missing-tooltip'
                  : unverified
                    ? 'usage.unverified-tooltip'
                    : cached
                      ? 'usage.cached-tooltip'
                      : 'usage.badge-tooltip'
          )
    "
    @mouseenter="onEnter"
    @mouseleave="onLeave"
    @click.stop
  >
    <!-- Which account this figure belongs to. Only the number section takes
         the warn/crit/spent colour: the account did not go red, its quota did.
         The dashed "not current" cue stays on the whole pill, because
         mid-switch the name is already the NEW account and the number is
         still the old one. -->
    <template v-if="showName">
      <span
        class="usage-badge-name"
        :class="{ 'on-key': paneKey }"
        :role="paneKey ? 'img' : undefined"
        :aria-label="paneKey ? chipLabel : undefined"
        :title="chipTooltip"
      >
        <span class="usage-badge-name-text">{{ chipLabel }}</span>
        <!-- Narrow panes swap the name for its first character (CSS below);
             both are rendered because CSS cannot shorten text. -->
        <span class="usage-badge-name-initial" aria-hidden="true">{{ chipInitial }}</span>
      </span>
      <span v-if="!paneKey" class="usage-badge-num" :class="[tier, { exhausted }]"
        >{{ badgeText }}<small v-if="badgeSmall">{{ badgeSmall }}</small></span
      >
    </template>
    <!-- Same caveats as ever: "spent" or a percentage mid-switch belongs to
         the PREVIOUS account, and ⚠ wins over a wait the user cannot act on
         (see badgeText / badgeSmall). -->
    <template v-else>{{ badgeText }}<small v-if="badgeSmall">{{ badgeSmall }}</small></template>
    <span
      v-if="loginEndsDays !== null"
      class="usage-badge-expiry"
      data-testid="usage-login-expiry"
      role="img"
      :aria-label="$t('usage.login-ends', { days: loginEndsDays }, loginEndsDays)"
    ></span>
  </span>
  <Teleport to="body">
    <div
      v-if="open && snap"
      ref="popRef"
      class="usage-pop"
      :style="popStyle"
      @mouseenter="onEnter"
      @mouseleave="onLeave"
    >
      <div class="usage-pop-head">
        <span class="usage-pop-provider">{{ agentKey }}</span>
        <span v-if="snap.planType" class="usage-pop-plan">{{ snap.planType }}</span>
        <select
          v-if="showFailover"
          class="usage-failover-mode"
          data-testid="pop-failover-mode"
          :value="failoverMode ?? 'notify'"
          :disabled="failoverBusy"
          :title="failoverModeTitle"
          :aria-label="$t('usage.auto-switch-pop-title')"
          @change="onFailoverModeChange(($event.target as HTMLSelectElement).value)"
        >
          <option v-for="mode in FAILOVER_MODES" :key="mode" :value="mode">
            {{ $t(`usage.failover-mode-${mode}`) }}
          </option>
        </select>
      </div>
      <!-- The whole account the badge may have cut short or reduced to its
           initial, next to the figures below. -->
      <div v-if="showName" class="usage-pop-account">{{ chipTooltip }}</div>
      <div v-if="loginEndsDays !== null" class="usage-pop-missing" data-testid="pop-login-expiry">
        {{ $t('usage.login-ends', { days: loginEndsDays }, loginEndsDays) }}
      </div>
      <div v-if="paneFollow !== undefined" class="usage-pane-follow">
        <div class="usage-pane-follow-top">
          <span class="usage-pane-follow-label">
            {{ $t('account-follow.follow-switch-label') }}
          </span>
          <button
            type="button"
            role="switch"
            class="usage-pane-follow-switch"
            data-testid="pane-follow-switch"
            :class="{ on: paneFollow === 'follow' }"
            :aria-checked="paneFollow === 'follow' ? 'true' : 'false'"
            :aria-label="$t('account-follow.follow-switch-label')"
            @click="emit('toggle-pane-follow')"
          />
        </div>
        <div class="usage-pane-follow-hint">{{ $t('account-follow.follow-switch-hint') }}</div>
      </div>
      <div v-if="expired" class="usage-pop-expired">{{ $t('usage.expired-tooltip') }}</div>
      <div v-if="cliMissing" class="usage-pop-missing">{{ $t('usage.cli-missing-tooltip') }}</div>
      <div v-if="unverified" class="usage-pop-missing">{{ $t('usage.unverified-tooltip') }}</div>
      <div v-if="pending" class="usage-pop-pending">
        {{ $t('usage.reading-now') }}<template v-if="readingFor"> · {{ $t('usage.reading-for', { time: readingFor }) }}</template>
      </div>
      <div v-if="exhausted" class="usage-pop-exhausted">
        {{ exhaustedReset
          ? $t('usage.exhausted-tooltip', { time: exhaustedReset })
          : $t('usage.exhausted-tooltip-no-reset') }}
      </div>
      <div v-if="cached" class="usage-pop-cached">
        {{ $t('usage.cached-at', { time: formatResetAbsolute(snap.lastSuccessAt ?? snap.fetchedAt) }) }}
        · {{ $t('usage.refresh-status', { status: refreshStatusLabel(snap.refreshStatus) }) }}
      </div>
      <div v-if="refreshError" class="usage-pop-reason">
        {{ $t(pending ? 'usage.last-refresh-error' : 'usage.refresh-error', { reason: refreshError }) }}
      </div>
      <div v-if="cached && snap.staleExpired" class="usage-pop-expired">
        {{ $t('usage.cached-reset-expired') }}
      </div>
      <div v-if="sessionNote" class="usage-row" data-part="session-note">
        <div class="usage-row-top">
          <span class="usage-row-label" v-truncate>{{ $t('usage.window-claude-session') }}</span>
          <span class="usage-row-left" :class="{ ok: sessionNote === 'unlimited' }">
            {{ $t(`usage.window-${sessionNote}`) }}
          </span>
        </div>
        <div v-if="sessionNote === 'unlimited'" class="usage-row-reset">
          {{ $t('usage.window-unlimited-note') }}
        </div>
      </div>
      <div v-for="w in snap.windows" :key="w.kind + w.label" class="usage-row">
        <div class="usage-row-top">
          <span class="usage-row-label" v-truncate>{{ w.label }}</span>
          <span v-if="w.expired" class="usage-row-left crit">
            {{ $t('usage.cached-window-expired') }}
          </span>
          <span v-else class="usage-row-left" :class="rowTier(w)">
            {{ $t('usage.remaining', { pct: rowRemaining(w) }) }}
          </span>
        </div>
        <div v-if="!w.expired" class="usage-bar">
          <div class="usage-bar-fill" :class="rowTier(w)" :style="{ width: rowBarWidth(w) }" />
        </div>
        <div
          v-if="!w.expired && rowResetLine(w)"
          class="usage-row-reset"
          :title="rowReset(w) ? $t('usage.resets-in', { time: rowReset(w) }) : ''"
        >
          {{ rowResetLine(w) }}
        </div>
      </div>
      <div class="usage-pop-switch">
        <div v-if="canSwitch" class="usage-pop-switch-title" :class="{ crit: critSwitch }">
          {{ critSwitch
            ? $t('usage.switch-low')
            : followMode
              ? $t('usage.follow-default-title')
              : anyAccountDir && !liveMode ? $t('usage.pane-default-title') : $t('usage.switch-title') }}
        </div>
        <!-- A row here swaps the live claude login under every pane on it;
             point at the per-account folder for a second account instead. -->
        <div v-if="canSwitch && swapsLiveLogin" class="usage-acct-live-guidance">
          {{ $t('usage.switch-live-guidance') }}
        </div>
        <div v-if="canSwitch && liveMode && (pins?.fixedCount() || pins?.onKeyCount())" class="usage-acct-pin-hint">
          <span v-if="pins.fixedCount()">{{ $t('usage.pinned-hint', { count: pins.fixedCount() }) }}</span>
          <button class="usage-acct-unpin" :title="$t('usage.unpin-all-tooltip')" @click="unpinAll">
            {{ $t('usage.unpin-all') }}
          </button>
        </div>
        <div v-if="canSwitch && followMode" class="usage-acct-follow-hint">
          {{ follow?.followingCount()
            ? $t('usage.follow-hint', { count: follow.followingCount() })
            : $t('usage.follow-hint-none') }}
        </div>
        <div v-if="canSwitch" class="usage-acct-list" role="listbox">
          <!-- Each row is a button so a click anywhere on it switches; the
               pencil is its sibling rather than a child, because a button
               inside a button is not valid markup. -->
          <div class="usage-acct-row">
            <input
              v-if="renamingId === ''"
              :ref="setRenameInput"
              v-model="renameDraft"
              class="usage-acct-rename"
              :placeholder="rowLabel(null, $t('usage.switch-default'))"
              :aria-label="$t('usage.rename-account')"
              @keydown.enter.prevent="commitRename"
              maxlength="64"
              @keydown.esc.stop.prevent="cancelRename"
              @blur="commitRename"
              @click.stop
            />
            <button
              v-else
              class="usage-acct"
              role="option"
              :class="{ active: activeProfileId === '' }"
              :aria-selected="activeProfileId === ''"
              :disabled="switching !== null"
              @click="onRowClick('')"
            >
              <span class="usage-acct-av default">{{
                avatarInitial(rowLabel(null, $t('usage.switch-default')))
              }}</span>
              <span class="usage-acct-text">
                <span class="usage-acct-name" v-truncate>{{ rowLabel(null, $t('usage.switch-default')) }}</span>
                <span v-if="rowEmail(null)" class="usage-acct-email" v-truncate>{{ rowEmail(null) }}</span>
                <span v-if="!needText('') && acctSignedOut(null)" class="usage-acct-out">{{
                  $t('settings.accounts.cli.not-signed-in')
                }}</span>
              </span>
              <span v-if="queuedHere && activeProfileId === ''" class="usage-acct-tag queued" data-testid="pop-tag-queued">{{ $t('usage.auto-switch-tag-queued', { to: queuedHere.to }) }}</span>
              <span v-else-if="isFailoverNext('')" class="usage-acct-tag" data-testid="pop-tag-next">{{ $t('usage.auto-switch-tag-next') }}</span>
              <span v-else-if="isFailoverSame('')" class="usage-acct-tag" data-testid="pop-tag-same">{{ $t('usage.auto-switch-tag-same') }}</span>
              <span v-if="needText('')" class="usage-acct-need">{{ needText('') }}</span>
              <!-- Signed out: the state sits under the name (in .usage-acct-text), not beside it. -->
              <template v-else-if="acctSignedOut(null)" />
              <span
                v-else-if="acctPct(null)"
                class="usage-acct-pct"
                :class="[acctTier(null), { stale: acctStale(null) }]"
                :title="acctTitle(null)"
                >{{ acctStale(null) ? '~' : '' }}{{ acctPct(null) }}</span
              >
              <span
                v-else-if="acctPending(null)"
                class="usage-acct-pct stale"
                :title="acctTitle(null)"
                >{{ $t('usage.reading-short') }}</span
              >
              <span v-if="switching === ''" class="usage-acct-spin" aria-hidden="true" />
              <span v-else-if="activeProfileId === ''" class="usage-acct-tick">✓</span>
            </button>
            <button
              v-if="renamingId !== ''"
              class="usage-acct-edit"
              :title="$t('usage.rename-account')"
              :aria-label="$t('usage.rename-account')"
              @click.stop="startRename('')"
            >
              ✎
            </button>
            <!-- Its own line under the row, so buttons beside the account never cut it short. -->
            <span v-if="acctReset(null)" class="usage-acct-reset" :class="acctReset(null)?.tone" data-testid="acct-reset" v-truncate>{{ acctReset(null)?.text }}</span>
          </div>
          <div v-for="p in switchProfiles" :key="p.id" class="usage-acct-row">
            <input
              v-if="renamingId === p.id"
              :ref="setRenameInput"
              v-model="renameDraft"
              class="usage-acct-rename"
              :placeholder="rowLabel(p.id)"
              :aria-label="$t('usage.rename-account')"
              @keydown.enter.prevent="commitRename"
              maxlength="64"
              @keydown.esc.stop.prevent="cancelRename"
              @blur="commitRename"
              @click.stop
            />
            <button
              v-else
              class="usage-acct"
              role="option"
              :class="{ active: activeProfileId === p.id }"
              :aria-selected="activeProfileId === p.id"
              :disabled="switching !== null"
              @click="onRowClick(p.id)"
            >
              <span class="usage-acct-av" :style="{ background: avatarColor(p.id) }">{{
                avatarInitial(rowLabel(p.id))
              }}</span>
              <span class="usage-acct-text">
                <span class="usage-acct-name" v-truncate>{{ rowLabel(p.id) }}</span>
                <span v-if="rowEmail(p.id)" class="usage-acct-email" v-truncate>{{ rowEmail(p.id) }}</span>
                <span v-if="!needText(p.id) && acctSignedOut(p.id)" class="usage-acct-out">{{
                  $t('settings.accounts.cli.not-signed-in')
                }}</span>
              </span>
              <span v-if="queuedHere && activeProfileId === p.id" class="usage-acct-tag queued" data-testid="pop-tag-queued">{{ $t('usage.auto-switch-tag-queued', { to: queuedHere.to }) }}</span>
              <span v-else-if="isFailoverNext(p.id)" class="usage-acct-tag" data-testid="pop-tag-next">{{ $t('usage.auto-switch-tag-next') }}</span>
              <span v-else-if="isFailoverSame(p.id)" class="usage-acct-tag" data-testid="pop-tag-same">{{ $t('usage.auto-switch-tag-same') }}</span>
              <span v-if="needText(p.id)" class="usage-acct-need">{{ needText(p.id) }}</span>
              <!-- Signed out: the state sits under the name (in .usage-acct-text), not beside it. -->
              <template v-else-if="acctSignedOut(p.id)" />
              <span
                v-else-if="acctPct(p.id)"
                class="usage-acct-pct"
                :class="[acctTier(p.id), { stale: acctStale(p.id) }]"
                :title="acctTitle(p.id)"
                >{{ acctStale(p.id) ? '~' : '' }}{{ acctPct(p.id) }}</span
              >
              <span
                v-else-if="acctPending(p.id)"
                class="usage-acct-pct stale"
                :title="acctTitle(p.id)"
                >{{ $t('usage.reading-short') }}</span
              >
              <span v-if="switching === p.id" class="usage-acct-spin" aria-hidden="true" />
              <span v-else-if="activeProfileId === p.id || keyIsNewPaneDefault(p.id)" class="usage-acct-tick">✓</span>
            </button>
            <button
              v-if="renamingId !== p.id && canReopenOnKey(p.id)"
              class="usage-acct-continue"
              data-testid="pop-key-reopen"
              :title="$t('usage.key-reopen-tooltip', { account: rowLabel(p.id) })"
              @click.stop="continueWith(p.id)"
            >
              {{ $t('usage.key-reopen') }}
            </button>
            <button
              v-else-if="!followMode && !liveMode && renamingId !== p.id && !isPaneKey(p.id) && canContinueWith(p.id)"
              class="usage-acct-continue"
              :title="$t('usage.continue-with-tooltip', { account: rowLabel(p.id) })"
              @click.stop="continueWith(p.id)"
            >
              {{ $t('usage.continue-with') }}
            </button>
            <button
              v-else-if="!followMode && !liveMode && renamingId !== p.id && !isPaneKey(p.id) && needsDirSignIn(p.id)"
              class="usage-acct-signin"
              :class="{ 'own-line': acctSignedOut(p.id) }"
              :title="$t('usage.dir-sign-in-tooltip')"
              @click.stop="signInDir(p.id)"
            >
              {{ $t('usage.dir-sign-in') }}
            </button>
            <button
              v-if="renamingId !== p.id"
              class="usage-acct-edit"
              :title="$t('usage.rename-account')"
              :aria-label="$t('usage.rename-account')"
              @click.stop="startRename(p.id)"
            >
              ✎
            </button>
            <span v-if="acctReset(p.id)" class="usage-acct-reset" :class="acctReset(p.id)?.tone" data-testid="acct-reset" v-truncate>{{ acctReset(p.id)?.text }}</span>
          </div>
        </div>
        <button class="usage-acct-manage" @click="openAccountSettings">
          <span class="usage-acct-manage-icon">＋</span>
          <span>{{ $t('usage.switch-manage') }}</span>
        </button>
        <div v-if="showFailover || queuedHere" class="usage-failover-foot" data-testid="pop-failover-foot">
          <span v-if="queuedHere" class="usage-failover-queued" data-testid="pop-failover-queued">
            <span class="usage-acct-spin" aria-hidden="true" />{{ queuedHere.paneName
              ? $t('usage.auto-switch-queued-pane', { to: queuedHere.to, pane: queuedHere.paneName })
              : $t('usage.auto-switch-queued', { to: queuedHere.to, n: Math.max(1, queuedHere.waiting) }) }}
          </span>
          <button type="button" class="usage-failover-open" data-testid="pop-failover-log" @click="openSwitchLog">
            {{ $t('usage.auto-switch-log-short') }}
          </button>
        </div>
      </div>
      <div v-if="!paneKey" class="usage-pop-updated">
        {{ $t('usage.updated', { time: formatResetAbsolute(snap.fetchedAt) }) }}
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.usage-badge {
  font-size: 9px;
  font-weight: 600;
  border-radius: 999px;
  padding: 1px 6px;
  letter-spacing: 0.2px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: default;
  color: var(--text-secondary);
  background: var(--bg-subtle);
  border: 1px solid var(--border-default);
}
.usage-badge.warn {
  color: var(--attention-fg);
  background: var(--attention-subtle);
  border-color: var(--attention-muted);
}
.usage-badge.crit {
  color: var(--danger-fg);
  background: var(--danger-deep);
  border-color: var(--danger-fg);
}
/* Out of quota: solid fill, so it does not read as "nearly out" at a glance. */
.usage-badge.exhausted {
  color: var(--text-on-emphasis);
  background: var(--danger-emphasis);
  border-color: var(--danger-emphasis);
}
.usage-pop-exhausted {
  font-size: 10px;
  color: var(--danger-fg);
  margin-bottom: 6px;
}
.usage-badge.cached {
  border-style: dashed;
}
/* A read is in flight: the number shown is an earlier one, so keep the dashed
   "not current" cue rather than let it pass for the new account's figure. */
.usage-badge.pending {
  border-style: dashed;
  opacity: 0.85;
}
.usage-badge small {
  margin-left: 2px;
  font-size: 8px;
  font-weight: 500;
}
/* Sectioned pill: the account name and its figure share one border so the
   number visibly belongs to that account. Padding moves to the sections. */
.usage-badge.has-name {
  display: inline-flex;
  align-items: stretch;
  padding: 0;
  overflow: hidden;
}
.usage-badge-name {
  display: inline-flex;
  align-items: center;
  max-width: 84px;
  padding: 1px 5px;
  overflow: hidden;
  color: var(--text-secondary);
  border-right: 1px solid var(--border-default);
}
.usage-badge-name-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.usage-badge-name-initial {
  display: none;
}
.usage-badge-num {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
}
/* Only the figure takes the state colour — the account is not "critical",
   its quota is. */
.usage-badge-num.warn {
  color: var(--attention-fg);
  background: var(--attention-subtle);
}
.usage-badge-num.crit {
  color: var(--danger-fg);
  background: var(--danger-deep);
}
.usage-badge-num.exhausted {
  color: var(--text-on-emphasis);
  background: var(--danger-emphasis);
}
/* Narrow panes: the name collapses to its first character. The header
   declares `container: cli-pane-header` (TerminalPane.vue). */
@container cli-pane-header (max-width: 360px) {
  .usage-badge-name {
    max-width: none;
    width: 14px;
    padding: 0;
    justify-content: center;
  }
  .usage-badge-name-text {
    display: none;
  }
  .usage-badge-name-initial {
    display: inline;
  }
}
/* Narrower still (three panes in a small window): the figure alone, so it
   always fits beside the name. The account and the trailing note are in the
   tooltip and popover; a cached figure keeps its dashed border. */
@container cli-pane-header (max-width: 300px) {
  .usage-badge small {
    display: none;
  }
}
@container cli-pane-header (max-width: 200px) {
  .usage-badge-name {
    display: none;
  }
  /* No figure beside it: without the initial the pill would be empty. */
  .usage-badge-name.on-key {
    display: inline-flex;
  }
}
.usage-pop {
  position: fixed;
  z-index: 300;
  width: 260px;
  background: var(--bg-overlay);
  border: 1px solid var(--border-default);
  border-radius: 8px;
  padding: 10px 12px;
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.45);
  font-size: var(--font-2xs);
  color: var(--text-secondary);
}
.usage-pop-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 6px;
}
.usage-pop-account {
  margin: -2px 0 6px;
  font-size: var(--font-2xs);
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}
.usage-pop-provider {
  font-weight: 700;
  text-transform: capitalize;
  color: var(--text-bright);
}
.usage-pop-plan {
  font-size: var(--font-3xs);
  text-transform: capitalize;
  color: var(--text-secondary);
}
.usage-badge-expiry {
  flex: none;
  align-self: center;
  display: inline-block;
  width: 5px;
  height: 5px;
  margin: 0 4px 0 3px;
  border-radius: 50%;
  background: var(--attention-fg);
  vertical-align: middle;
}
.usage-pop-expired {
  color: var(--danger-fg);
  margin-bottom: 6px;
}
.usage-pop-cached,
.usage-pop-missing {
  color: var(--attention-fg);
  margin-bottom: 6px;
}
.usage-pop-pending {
  color: var(--accent-fg);
  font-weight: 600;
  margin-bottom: 6px;
}
/* The backend's own sentence — it can be long, so let it wrap rather than
   widen the popover or clip the half that says what actually went wrong. */
.usage-pop-reason {
  color: var(--text-secondary);
  margin-bottom: 6px;
  overflow-wrap: anywhere;
}
.usage-row {
  margin-bottom: 8px;
}
.usage-row-top {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 3px;
}
.usage-row-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.usage-row-left {
  flex-shrink: 0;
  font-weight: 600;
}
.usage-row-left.warn {
  color: var(--attention-fg);
}
.usage-row-left.crit {
  color: var(--danger-fg);
}
.usage-bar {
  height: 4px;
  border-radius: 999px;
  background: var(--bg-muted);
  overflow: hidden;
}
.usage-bar-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--success-fg);
}
.usage-bar-fill.warn {
  background: var(--attention-fg);
}
.usage-bar-fill.crit {
  background: var(--danger-fg);
}
.usage-row-reset {
  margin-top: 2px;
  font-size: var(--font-3xs);
  opacity: 0.8;
}
.usage-pop-switch {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--border-default);
}
/* This pane's own follow flag, above everything else in the popover. */
.usage-pane-follow {
  margin: 0 0 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--border-muted);
}
.usage-pane-follow-top {
  display: flex;
  align-items: center;
  gap: 8px;
}
.usage-pane-follow-label {
  flex: 1;
  min-width: 0;
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--text-primary);
}
.usage-pane-follow-switch {
  position: relative;
  flex-shrink: 0;
  width: 26px;
  height: 14px;
  padding: 0;
  border: 1px solid var(--border-default);
  border-radius: 7px;
  background: var(--bg-subtle);
  cursor: pointer;
}
.usage-pane-follow-switch::after {
  content: '';
  position: absolute;
  top: 1px;
  left: 1px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--text-muted);
  transition: transform 0.12s ease;
}
.usage-pane-follow-switch.on {
  border-color: var(--accent-muted);
  background: var(--accent-subtle);
}
.usage-pane-follow-switch.on::after {
  background: var(--accent-fg);
  transform: translateX(12px);
}
.usage-pane-follow-hint {
  margin-top: 2px;
  font-size: var(--font-3xs);
  color: var(--text-tertiary, var(--text-secondary));
}
.usage-pop-switch-title {
  font-size: var(--font-3xs);
  font-weight: 600;
  margin-bottom: 4px;
  color: var(--text-secondary);
}
.usage-pop-switch-title.crit {
  color: var(--danger-fg);
}
.usage-acct-pin-hint {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: -2px 0 6px;
  font-size: var(--font-3xs);
  color: var(--text-tertiary, var(--text-secondary));
}
.usage-acct-pin-hint span {
  flex: 1;
  min-width: 0;
}
.usage-acct-unpin {
  flex-shrink: 0;
  padding: 2px 8px;
  border: 1px solid var(--accent-muted);
  border-radius: var(--radius-xs);
  background: var(--accent-subtle);
  color: var(--accent-fg);
  font-size: var(--font-3xs);
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}
.usage-acct-unpin:hover {
  border-color: var(--accent-fg);
}
.usage-acct-follow-hint,
.usage-acct-live-guidance {
  font-size: var(--font-3xs);
  color: var(--text-tertiary, var(--text-secondary));
  margin: -2px 0 4px;
}
.usage-acct-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
/* Row + its pencil. The pencil only appears on hover so the list reads as a
   switcher first and a rename surface second. */
.usage-acct-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  border-radius: 6px;
}
.usage-acct-row .usage-acct {
  flex: 1;
  min-width: 0;
}
.usage-acct-edit {
  flex-shrink: 0;
  visibility: hidden;
  padding: 2px 5px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--font-3xs);
  cursor: pointer;
}
.usage-acct-row:hover .usage-acct-edit,
.usage-acct-edit:focus-visible {
  visibility: visible;
}
.usage-acct-edit:hover {
  color: var(--accent-fg);
  background: var(--bg-hover);
}
/* Row actions for accounts with their own config dir. Always visible: the
   sign-in hint is how the user learns an account still needs it. */
.usage-acct-continue,
.usage-acct-signin {
  flex-shrink: 0;
  padding: 2px 6px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--accent-fg);
  font-size: var(--font-3xs);
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}
.usage-acct-signin {
  color: var(--attention-fg);
}
/* A signed-out row: the button takes its own line under the name, so it never squeezes the name. */
.usage-acct-signin.own-line {
  /* After the rename pencil, which stays on the name's line, and before the reset line. */
  order: 1;
  flex-basis: 100%;
  margin: -4px 0 2px 28px;
  text-align: left;
}
.usage-acct-continue:hover,
.usage-acct-signin:hover {
  background: var(--bg-hover);
}
.usage-acct-rename {
  flex: 1;
  min-width: 0;
  padding: 4px 6px;
  border: 1px solid var(--accent-fg);
  border-radius: 6px;
  background: var(--bg-elevated);
  color: var(--text-bright);
  font-size: var(--font-2xs);
  font-family: inherit;
}
.usage-acct {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  text-align: left;
  padding: 5px 6px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--font-2xs);
  cursor: pointer;
  transition:
    background 0.12s ease,
    color 0.12s ease;
}
.usage-acct:hover {
  background: var(--bg-hover);
}
.usage-acct:disabled {
  cursor: default;
}
/* Only the untouched rows dim — the one being switched to keeps full contrast
   so the spinner reads as "this one", not "everything is busy". */
.usage-acct:disabled:not(:has(.usage-acct-spin)) {
  opacity: 0.5;
}
.usage-acct:disabled:hover {
  background: transparent;
}
.usage-acct-spin {
  flex-shrink: 0;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  border: 1.5px solid var(--border-strong);
  border-top-color: var(--accent-fg);
  animation: usage-acct-spin 0.6s linear infinite;
}
@keyframes usage-acct-spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .usage-acct-spin {
    animation: none;
  }
}
.usage-acct.active {
  color: var(--text-bright);
  font-weight: 600;
}
.usage-acct-av {
  flex-shrink: 0;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: var(--font-3xs);
  font-weight: 700;
  color: #fff;
}
.usage-acct-av.default {
  background: var(--border-strong);
}
.usage-acct.active .usage-acct-av {
  box-shadow:
    0 0 0 2px var(--bg-overlay),
    0 0 0 3px var(--accent-fg);
}
.usage-acct-text {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
}
.usage-acct-name,
.usage-acct-email {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.usage-acct-email {
  font-size: var(--font-3xs);
  color: var(--text-secondary);
}
/* A full line wide under the row, indented to the account name. */
.usage-acct-reset {
  order: 2;
  flex-basis: 100%;
  min-width: 0;
  margin-top: -4px;
  padding: 0 6px 4px 34px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--font-3xs);
  color: var(--text-secondary);
}
.usage-acct-reset.crit {
  color: var(--danger-fg);
}
.usage-acct-reset.ok {
  color: var(--success-fg);
}
.usage-acct-tick {
  flex-shrink: 0;
  font-size: var(--font-3xs);
  color: var(--accent-fg);
}
.usage-acct-pct {
  flex-shrink: 0;
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--text-secondary);
}
/* Signed-out rows take the quota slot but read as a state, not a number. */
.usage-acct-need {
  flex-shrink: 0;
  padding: 0 6px;
  border-radius: 99px;
  background: var(--attention-subtle);
  color: var(--attention-fg);
  font-size: var(--font-3xs);
  font-weight: 600;
  white-space: nowrap;
}
.usage-acct-out {
  flex-shrink: 0;
  font-size: var(--font-3xs);
  font-style: italic;
  color: var(--text-tertiary, var(--text-secondary));
}
.usage-acct-pct.warn {
  color: var(--attention-fg);
}
.usage-acct-pct.crit {
  color: var(--danger-fg);
}
/* Cached numbers: dimmed and underlined so a days-old reading never passes for
   a live one (the leading ~ carries it for screen readers too). */
.usage-acct-pct.stale {
  opacity: 0.6;
  text-decoration: underline dotted;
  text-underline-offset: 2px;
}
.usage-failover-mode {
  margin-left: auto;
  font-size: var(--font-2xs);
  color: var(--text-bright);
  background: var(--bg-base);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  padding: 1px 4px;
}
.usage-failover-foot { display: flex; align-items: center; gap: 8px; margin-top: 4px; padding-top: 6px; border-top: 1px solid var(--border-muted); }
.usage-failover-queued { display: inline-flex; align-items: center; gap: 6px; min-width: 0; color: var(--attention-fg); }
.usage-acct-tag {
  flex: none;
  padding: 0 6px;
  border-radius: 99px;
  background: var(--accent-subtle);
  color: var(--accent-fg);
  font-size: var(--font-2xs);
  white-space: nowrap;
}
.usage-acct-tag.queued { background: var(--attention-subtle); color: var(--attention-fg); }
.usage-failover-open {
  margin-left: auto;
  padding: 0;
  border: 0;
  background: none;
  color: var(--accent-fg);
  font-size: inherit;
  cursor: pointer;
}
.usage-failover-open:hover { text-decoration: underline; }
.usage-acct-manage {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  margin-top: 4px;
  padding: 5px 6px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--font-2xs);
  cursor: pointer;
  transition:
    background 0.12s ease,
    color 0.12s ease;
}
.usage-acct-manage:hover {
  background: var(--bg-hover);
  color: var(--accent-fg);
}
.usage-acct-manage-icon {
  flex-shrink: 0;
  width: 20px;
  text-align: center;
  font-size: var(--font-xs);
  font-weight: 600;
}
.usage-pop-updated {
  margin-top: 4px;
  font-size: 9.5px;
  opacity: 0.6;
}
</style>
