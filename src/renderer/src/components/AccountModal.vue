<script setup lang="ts">
// Navide account modal: sign in, create an account, or paste a token.
//
// Opened from the titlebar "Sign in" button, so it is the first thing a new
// user can find without knowing Settings exists. It is an in-app overlay like
// SettingsModal rather than its own OS window: the account is app-wide, and a
// modal cannot be left behind another window or opened twice.
//
// The server address is not shown or editable: it is built into the app
// (server_link.DEFAULT_SERVER_URL). A typo'd address used to produce a link
// that silently never dialled, and there was no correct value a user could
// have discovered on their own.
//
// Signed in, it is a wider two-column window: a sidebar and four pages
// (cloud/account/). The pages only draw; the polling, every action with its
// confirmation, and the error line stay in this file, and the pages report
// presses back up as events.
import { canonicalJson } from '../../../shared/canonicalJson'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { LegalRoute } from '../../../shared/legalLinks'
import { linkErrorKey } from '../lib/linkStatus'
import { usePairingState } from '../composables/usePairingState'
import NavideCloudMark from './NavideCloudMark.vue'
import MobileAppSection from './MobileAppSection.vue'
import type { useBackend } from '../composables/useBackend'
import { announceCloudSignIn } from '../composables/useCloudSignInFollow'
import AccountSidebar from './cloud/account/AccountSidebar.vue'
import AccountOverview from './cloud/account/AccountOverview.vue'
import AccountComputers from './cloud/account/AccountComputers.vue'
import AccountPhones from './cloud/account/AccountPhones.vue'
import AccountSecurity from './cloud/account/AccountSecurity.vue'
import RemoveComputerDialog from './cloud/account/RemoveComputerDialog.vue'
import RecoveryCodeDialog from './cloud/account/RecoveryCodeDialog.vue'
import { deviceLabel, type PaneGroupKey } from './cloud/account/paneGroups'
import {
  isAccountSection,
  type AccessRequest,
  type AccountSection,
  type BlockedEntry,
  type DeviceLimits,
  type LinkStatus,
  type NetworkDevice,
  type RecoveryCode,
  type RecoveryElsewhere,
  type NetworkSnapshot,
  type Pairing,
  type PendingDevice,
  type RemoveError,
  type TrustNotice,
} from './cloud/account/types'

/** Where an account without a password sets one (the server's reset page). */
const PASSWORD_RESET_URL = 'https://cloud.navide.dev/account/reset'

const props = defineProps<{
  open: boolean
  backend: ReturnType<typeof useBackend>
  /** The page to open on. Anything that is not a page name opens the overview. */
  initialSection?: string
}>()
const emit = defineEmits<{
  (e: 'close'): void
  /** The stored credential changed (sign-in, sign-out, token). */
  (e: 'changed'): void
  /** Show the pane-authorization rules, which live in the settings window. */
  (e: 'open-rules'): void
}>()

const { t } = useI18n()

type Mode = 'login' | 'register' | 'token'

const mode = ref<Mode>('login')
const email = ref('')
const password = ref('')
/** Write-only: the backend never sends a stored token back. */
const token = ref('')
const busy = ref(false)
const error = ref('')
const status = ref<LinkStatus | null>(null)
/** Resend runs on its own flag so it cannot grey out sign-out beside it. */
const resending = ref(false)
const resent = ref(false)
/**
 * Whether this account still owes us a confirmed e-mail address.
 *
 * Seeded from the register/login reply so the notice is up the instant the
 * account exists, then confirmed by the status poll — but only while the link
 * is connected, because a reconnecting link reports no flag and a verified user
 * must not be told to check their mail every time the socket blinks.
 *
 * The confirming click happens in a browser this app never sees, so this only
 * clears on a reconnect or on a resend that comes back already verified.
 */
const verifyPending = ref(false)

// Read from the shared state, not from this window's own snapshot: the prompt
// that pops up over everything reads the same endpoint, and two pollers a tick
// apart would let one surface ask a question the other had already answered —
// as well as costing two requests for one answer.
const pairingState = usePairingState(props.backend)
/**
 * The team space as the server last described it: devices, and the CLI panes
 * on each. Null until the first answer, which is why the section reserves its
 * height rather than growing when the data lands.
 */
const network = computed<NetworkSnapshot | null>(
  () => pairingState.snapshot.value as NetworkSnapshot | null,
)
/** Set only when the machine has no server at all — a link that is merely down
 *  still answers, with the last picture the server sent. */
const networkUnavailable = pairingState.unavailable

const signedIn = computed(() => Boolean(status.value?.accountEmail))
/** Before the first poll answers, nothing is known. Rendering that as "not
 *  signed in" is a claim — and the wrong one for everybody who is. */
const loaded = computed(() => status.value !== null)
/** Only a positive answer earns the tick; "unknown" is not "confirmed". */
const verified = computed(() => status.value?.emailVerified === true)
const state = computed(() => status.value?.state ?? 'unconfigured')

/**
 * Whether an action that needs the server can be attempted at all.
 *
 * Every one of these goes to the relay, and a link that is still dialling
 * answers them with "configured but not connected right now, retry shortly" —
 * a sentence that arrives *after* the click, which makes the button look broken
 * rather than unavailable. Reading the state the panel is already polling turns
 * that into something visible before the click.
 */
const linkReady = computed(() => state.value === 'connected')
/** A button that is off needs to say which kind of off. "Connecting" is worth
 *  waiting out; the others are not. */
const linkWaitReason = computed(() =>
  linkReady.value
    ? ''
    : state.value === 'waiting-for-keychain'
      ? t('settings.p2p.link-waiting-keychain')
      : state.value === 'connecting'
        ? t('settings.p2p.link-connecting')
        : t('settings.p2p.link-not-connected'),
)
/**
 * The socket's own words, under the sentence above.
 *
 * "Not connected" is the half the person can already see; which of "starting
 * up", "the address is not answering" and "your token was rejected" it is, is
 * the half that decides whether waiting is the right thing to do. Verbatim,
 * because paraphrasing a transport error loses the one detail that identifies
 * it.
 */
const linkErrorDetail = computed(() => (linkReady.value ? '' : status.value?.lastError ?? ''))
/**
 * The socket's failure in words, in the reader's language.
 *
 * The classifying is a pure function in lib/linkStatus so it can be tested by
 * what it returns rather than by which strings are still in this file — an
 * inline version passed every test while wired to the wrong branch. Falls back
 * to the original when that function has never seen the failure: the original
 * stays in the `title` either way.
 */
const linkErrorPlain = computed(() => {
  const raw = linkErrorDetail.value
  if (!raw) return ''
  const key = linkErrorKey(raw)
  return key ? t(`settings.p2p.${key}`) : raw
})
/** Seconds until the loop dials again, when it is going to. Absent for the two
 *  states where waiting is not what fixes it. */
const linkRetryIn = computed(() => (linkReady.value ? 0 : status.value?.nextRetryInS ?? 0))
/**
 * One lamp for the link, everywhere it appears.
 *
 * There were two: this one, and an inline expression on the link card that read
 * `network.state` and knew only "connected or not" — so a rejected token showed
 * amber in one place and red in another, on the same screen, about the same
 * fact. The state comes from `p2p.link.status` in all three places now; the
 * network snapshot has its own reasons to be a poll behind.
 */
function dotFor(value: string): string {
  if (value === 'connected') return 'ok'
  if (value === 'unauthorized') return 'err'
  if (value === 'unreachable') return 'warn'
  return 'idle'
}
const dotClass = computed(() => dotFor(state.value))

/** "Connecting" resolves on its own, so the modal keeps asking while open. */
let timer: ReturnType<typeof setInterval> | null = null

async function loadStatus(): Promise<void> {
  try {
    const resp = await props.backend.send<{ status: LinkStatus }>('p2p.link.status', {})
    if (resp.ok && resp.payload?.status) {
      status.value = resp.payload.status
      if (resp.payload.status.state === 'connected') {
        verifyPending.value = resp.payload.status.emailVerified === false
      }
    }
  } catch {
    /* non-fatal: the status line keeps its last value */
  }
}

/**
 * Re-read the network view.
 *
 * The backend keeps its own copy current from the server's `sessions.changed`
 * and `presence.changed` pushes — a device going offline touches no session
 * row, so both are needed and both are already subscribed to — which makes this
 * a read of a cache rather than a request to the server. The read itself lives
 * in the shared state, so an action here and the prompt over the app are
 * looking at one answer.
 */
const loadNetwork = pairingState.refresh

/** How many agent widgets the phones page counts; null hides the line. Read
 *  only while that page is open, and left null when the read fails. */
const widgetCount = ref<number | null>(null)
async function loadWidgets(): Promise<void> {
  if (section.value !== 'phones') return
  const resp = await props.backend.send('agent_widgets.summary', {})
  const count = (resp.payload as { count?: unknown } | undefined)?.count
  widgetCount.value = resp.ok && typeof count === 'number' ? count : null
}

/** Trusted phones on this machine, for the sidebar and the overview; null
 *  until read, and when the read fails. Not on the timer: the read can ask the
 *  server, so it runs on open and again on every `p2p.mobile.changed`. */
const phoneCount = ref<number | null>(null)
async function loadPhones(): Promise<void> {
  try {
    const resp = await props.backend.send<{ phones?: unknown }>('p2p.mobile.state', {})
    const phones = resp.payload?.phones
    phoneCount.value = resp.ok && Array.isArray(phones) ? phones.length : null
  } catch {
    phoneCount.value = null
  }
}
const shownPhoneCount = computed(() => (signedIn.value ? phoneCount.value : null))
let offPhones: (() => void) | null = null
/** A new recovery code waiting to be saved here, and one waiting on another
 *  computer instead. Read on every tick: both are local reads (the other
 *  computer's is the backend's cached copy), and either changes the sidebar. */
const recovery = ref<RecoveryCode | null>(null)
const recoveryElsewhereRaw = ref<{ deviceId: string; name: string; at: string } | null>(null)
/** Whether a code can be entered or replaced: the account has widget keys.
 *  Null from the backend means it cannot tell now (the link is down): the last
 *  answer since the window opened stands, so the rows do not come and go. */
const recoveryAvailable = ref(false)
async function loadRecovery(): Promise<void> {
  if (!signedIn.value) { recovery.value = null; recoveryElsewhereRaw.value = null; recoveryAvailable.value = false; return }
  const resp = await props.backend.send('agent_widgets.recovery.pending', {})
  if (!resp?.ok) return
  const p = (resp.payload ?? {}) as { code?: unknown; elsewhere?: unknown; available?: unknown }
  if (typeof p.available === 'boolean') recoveryAvailable.value = p.available
  recovery.value = typeof p.code === 'string' && p.code ? { code: p.code } : null
  const other = p.elsewhere as { deviceId?: unknown; name?: unknown; at?: unknown } | null | undefined
  recoveryElsewhereRaw.value =
    other && typeof other.deviceId === 'string' && typeof other.at === 'string'
      ? { deviceId: other.deviceId, name: typeof other.name === 'string' && other.name ? other.name : other.deviceId, at: other.at }
      : null
}

/** Everything the modal shows, on one tick of the one timer. */
async function refresh(): Promise<void> {
  // The recovery read needs to know whether the window is signed in.
  await Promise.all([loadStatus().then(loadRecovery), loadNetwork(), loadWidgets()])
}

/** The user wrote the code down; the backend erases it when the last four match. */
async function confirmRecovery(last4: string): Promise<void> {
  const resp = await props.backend.send('agent_widgets.recovery.confirm', { last4 })
  if (resp?.ok && (resp.payload as { confirmed?: unknown } | undefined)?.confirmed === true) recovery.value = null
  await loadRecovery()
}

/** Set when replacing the code answers `recovery_changed`: another computer
 *  had just replaced it. */
const recoveryRaced = ref(false)

/** Making a new code here (the security page's button). The new code is the
 *  pending one the backend keeps until it is confirmed, so the next read shows
 *  it too. The error is an i18n key. */
const replaceBusy = ref(false)
const replaceError = ref('')
async function replaceRecovery(): Promise<void> {
  replaceBusy.value = true
  replaceError.value = ''
  try {
    const resp = await props.backend.send('agent_widgets.recovery.replace', {})
    const code = (resp?.payload as { code?: unknown } | undefined)?.code
    if (resp?.ok && typeof code === 'string' && code) {
      recovery.value = { code }
      recoveryRaced.value = false
      return
    }
    const why = (resp?.error as { code?: unknown } | undefined)?.code
    if (why === 'recovery_changed') {
      recoveryRaced.value = true
      await loadRecovery()
      return
    }
    replaceError.value = why === 'needs_recovery_code'
      ? 'account.recovery.replace-needs-code'
      : 'account.recovery.replace-failed'
  } finally {
    replaceBusy.value = false
  }
}

/** Entering the saved code (the security page's entry). The error is an i18n key. */
const recoveryDialog = ref<{ open: boolean; error: string; busy: boolean }>({ open: false, error: '', busy: false })
const RECOVERY_ERRORS: Record<string, string> = {
  wrong_code: 'account.recovery.dialog-wrong',
  bad_code: 'account.recovery.dialog-bad-code',
  no_recovery: 'account.recovery.dialog-no-recovery',
}
function openRecoveryDialog(): void {
  recoveryDialog.value = { open: true, error: '', busy: false }
}
async function submitRecovery(code: string): Promise<void> {
  recoveryDialog.value = { ...recoveryDialog.value, busy: true, error: '' }
  // A dropped connection or a timeout rejects: the same as a refusal, so the
  // dialog is usable again.
  const resp = await props.backend.send('agent_widgets.recovery.join', { code }).catch(() => null)
  if (resp?.ok) {
    recoveryDialog.value = { open: false, error: '', busy: false }
    await Promise.all([loadRecovery(), loadWidgets()])
    return
  }
  if (!recoveryDialog.value.open) return // cancelled while it waited
  const code_ = (resp?.error as { code?: unknown } | undefined)?.code
  recoveryDialog.value = {
    open: true,
    busy: false,
    error: (typeof code_ === 'string' && RECOVERY_ERRORS[code_]) || 'account.recovery.dialog-failed',
  }
}

const trustNotices = computed<TrustNotice[]>(() => network.value?.trustNotices ?? [])
const trustPending = computed<PendingDevice[]>(() => network.value?.trustPending ?? [])
const trustLocked = computed(() => network.value?.trustLocked ?? '')
const trustFull = computed(() => network.value?.trustLockedCode === 'full')
/** The last read did not come back. Says only that, because a failed read says
 *  nothing about the socket — see usePairingState. */
const readFailed = pairingState.readFailed
/** The stop is a read that may succeed on the next try. Same card, but no offer
 *  to erase everything: a keychain locked for a moment has nothing wrong with
 *  it to erase, and that offer is the one act here nobody can undo. */
const trustLockedTransient = computed(() => network.value?.trustLockedTransient === true)
const trustDamaged = computed(() => network.value?.trustDamaged === true)
const trustJournalProblem = computed(() => network.value?.trustJournalProblem ?? '')
/** Two clicks, not one: the first only reveals what the second costs. A single
 *  button beside an explanation of a lock is a button people press to make the
 *  red text go away. */
const rebuildArmed = ref(false)
const rebuildDone = ref(false)

/**
 * Erase this machine's trust record and start again.
 *
 * Carries a confirmation token like every other trust-changing act, which is
 * what keeps it out of reach of MCP and the plugin broker — they talk to the
 * backend directly and cannot mint one. The backend refuses it outright unless
 * the store is genuinely locked.
 */
async function rebuildTrust(): Promise<void> {
  if (pending.value) return
  pending.value = 'trust-rebuild'
  try {
    const resp = await props.backend.send(
      'p2p.trust.rebuild',
      await withConfirmation('p2p.trust.rebuild', '', {}),
    )
    if (!resp.ok) {
      error.value = resp.error?.message ?? t('account.err-generic')
      return
    }
    rebuildArmed.value = false
    rebuildDone.value = true
    await loadNetwork()
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    pending.value = ''
  }
}
const paused = computed(() => status.value?.paused === true)

/** Which switch or notice is mid-flight, so a double click cannot act twice. */
const pending = ref('')

/**
 * Turn the cross-device link off, or back on.
 *
 * Signing out was the only way to stop this machine talking to the server, and
 * it throws the credential away — so "off for now" cost the user their account
 * on this device. This keeps everything and closes the socket.
 */
async function togglePaused(): Promise<void> {
  if (pending.value) return
  pending.value = 'link'
  try {
    const resp = await props.backend.send<{ status: LinkStatus }>('p2p.link.set_paused', {
      paused: !paused.value,
    })
    if (resp.ok && resp.payload?.status) status.value = resp.payload.status
    await refresh()
  } catch {
    /* the switch shows whatever the next poll reports, which is the truth */
  } finally {
    pending.value = ''
  }
}

/** Clear a first-seen notice. The backend refuses this for a changed key, and
 *  the template does not offer the button there — see the section comment. */
async function dismissNotice(notice: TrustNotice): Promise<void> {
  if (pending.value) return
  pending.value = notice.key
  try {
    await props.backend.send('p2p.trust.notices.dismiss', { key: notice.key })
    await loadNetwork()
  } catch {
    /* left on screen; nothing was decided */
  } finally {
    pending.value = ''
  }
}

/**
 * "Not now": take a row off the card without answering it.
 *
 * The weakest button here, and deliberately so. Approving and blocking are
 * decisions and are written where they are enforced; this changes nothing about
 * what that machine may reach — it stays pinned, unapproved, and held to rules
 * that deny by default. It only stops an already-seen question being re-asked
 * every three seconds. The backend puts the row back the moment that device
 * knocks again, so it cannot be used to make a machine quietly go away.
 */
async function deferDevice(row: PendingDevice): Promise<void> {
  if (pending.value) return
  pending.value = row.deviceId
  try {
    await props.backend.send(
      'p2p.trust.device.defer',
      await withConfirmation('p2p.trust.device.defer', row.deviceId, { deviceId: row.deviceId }),
    )
    await loadNetwork()
  } catch {
    /* the row stays, and the next poll shows whatever is really true */
  } finally {
    pending.value = ''
  }
}

/**
 * Forget a device: drop the pin and everything decided with it.
 *
 * The way back out of a pairing, which this panel did not have — a device seen
 * once stayed pinned for good. It grants nothing, so unlike approving it does
 * not ask for a fingerprint to be compared; what it costs is that the machine
 * shows up as a first sighting again the next time it says anything.
 */
/** The computer the remove dialog is asking about; null when it is closed. */
const removeTarget = ref<NetworkDevice | null>(null)
const removeError = ref<RemoveError>('')

function openRemove(device: NetworkDevice): void {
  removeError.value = ''
  removeTarget.value = device
}

/**
 * Remove another computer from the account (devices.remove, password checked
 * by the server). A paired one is then unpaired here through the confirmed
 * path, so its pin does not outlive it.
 */
async function removeComputer(password: string): Promise<void> {
  const device = removeTarget.value
  if (!device || pending.value) return
  pending.value = device.deviceId
  removeError.value = ''
  try {
    const resp = await props.backend.send(
      'p2p.account.device.remove',
      await withConfirmation('p2p.account.device.remove', device.deviceId, { deviceId: device.deviceId, password }),
    )
    if (!resp.ok) {
      const code = resp.error?.code
      const reason = (resp.error?.details as { reason?: string } | undefined)?.reason
      if (code === 'AUTH_REJECTED' && reason === 'no_password') removeError.value = 'no-password'
      else if (code === 'AUTH_REJECTED') removeError.value = 'wrong-password'
      else if (code === 'RATE_LIMITED') removeError.value = 'rate-limited'
      else {
        removeTarget.value = null
        error.value = resp.error?.message ?? t('account.err-generic')
      }
      return
    }
    removeTarget.value = null
    pending.value = ''
    if (device.trustState === 'trusted') await unpairDevice(device.deviceId)
    else await loadNetwork()
  } catch (err) {
    removeTarget.value = null
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    if (pending.value === device.deviceId) pending.value = ''
  }
}

function openPasswordReset(): void {
  void window.agentTeam?.openExternal?.(PASSWORD_RESET_URL)
}

async function unpairDevice(deviceId: string): Promise<void> {
  if (pending.value || !deviceId) return
  pending.value = deviceId
  try {
    await props.backend.send(
      'p2p.trust.device.unpair',
      await withConfirmation('p2p.trust.device.unpair', deviceId, { deviceId }),
    )
    await loadNetwork()
  } catch {
    /* left on screen; nothing was decided */
  } finally {
    pending.value = ''
  }
}

/**
 * Ask main for a one-time confirmation, and fold it into the payload.
 *
 * The six actions that change who this machine trusts are refused by the
 * backend without one. Only a window can obtain it — MCP and the plugin broker
 * hold the same socket but have no path to the key — so this is what separates
 * "the person clicked it" from "an agent was talked into it by a remote peer".
 */
async function withConfirmation(
  action: string,
  deviceId: string,
  payload: Record<string, unknown> = {},
  subject = '',
): Promise<Record<string, unknown>> {
  const confirm = await window.agentTeam?.trustConfirm(action, deviceId, subject)
  // Sent through even when null: the backend's refusal names the reason, and
  // inventing a different one here would hide it.
  return { ...payload, confirm }
}

/** Whether the last copy of this machine's fingerprint just landed, so the
 *  button can say so rather than looking like it did nothing. */
const copiedFingerprint = ref(false)

async function copyFingerprint(): Promise<void> {
  const value = status.value?.selfFingerprint
  if (!value) return
  try {
    await navigator.clipboard?.writeText(value)
    copiedFingerprint.value = true
    window.setTimeout(() => { copiedFingerprint.value = false }, 1500)
  } catch {
    /* the value is selectable on screen either way, which is the point */
  }
}

const pairings = computed<Pairing[]>(() => pairingState.pairings.value as Pairing[])
/** Rounds that ended because one side refused a frame, with why. */
const pairingFailures = computed(() => pairingState.failures.value)
/** Everything waiting on a person, of either shape. */
const needsYouCount = computed(() => trustPending.value.length + accessRequests.value.length)

/**
 * Ask another machine to pair.
 *
 * A request, not a grant. The button this replaced pinned the other device on
 * the spot, without anybody there being asked or told; this puts a card on both
 * screens and writes nothing until two people have compared the same digits.
 */
async function startPairing(device: NetworkDevice): Promise<void> {
  if (pending.value) return
  pending.value = device.deviceId
  error.value = ''
  // Before the token is minted and before anything is sent. The confirmation is
  // an IPC round trip of its own, so acknowledging after it would still leave a
  // gap — and the gap is the whole complaint: the press produced nothing until
  // the far machine answered.
  pairingState.noteAsked(device.deviceId, deviceLabel(device))
  try {
    const resp = await props.backend.send(
      'p2p.pair.start',
      await withConfirmation('p2p.pair.start', device.deviceId, { deviceId: device.deviceId }),
    )
    if (!resp.ok) {
      const message = startPairingError(device, resp.error) ?? t('account.err-generic')
      error.value = message
      // Said on the card too. Clearing it instead would return the screen to
      // the silence this replaced, with the failure only in the panel below.
      pairingState.noteAskFailed(device.deviceId, message)
      return
    }
    await refresh()
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err)
    error.value = message
    pairingState.noteAskFailed(device.deviceId, message)
  } finally {
    pending.value = ''
  }
}

/**
 * What a refused "Pair" press says. Two refusals get a sentence that says what
 * to do next; the rest are the backend's own words, as before.
 */
function startPairingError(
  device: NetworkDevice,
  err: { code?: string; message?: string } | null | undefined,
): string | undefined {
  if (err?.code === 'TRUST_UNAVAILABLE') return t('settings.p2p.pair.trust-unavailable-start')
  if (err?.code === 'PAIRING_BUSY') {
    const row = pairings.value.find((r) => r.deviceId === device.deviceId)
    if (row?.expiresAt) {
      const minutes = Math.max(1, Math.ceil((row.expiresAt * 1000 - Date.now()) / 60000))
      return t('settings.p2p.pair.busy', { device: deviceLabel(device), minutes })
    }
  }
  return err?.message
}

/**
 * Answer "do the digits match?".
 *
 * Refusing is as much a decision as accepting, so both carry a confirmation
 * token and both tell the other side — a refusal that only closed this card
 * would leave the other machine waiting out the five minutes.
 */
async function answerPairing(row: Pairing, accept: boolean): Promise<void> {
  if (pending.value) return
  pending.value = row.deviceId
  error.value = ''
  try {
    const resp = await props.backend.send(
      'p2p.pair.confirm',
      await withConfirmation('p2p.pair.confirm', row.deviceId, {
        deviceId: row.deviceId,
        accept,
      }),
    )
    if (!resp.ok) {
      error.value = resp.error?.message ?? t('account.err-generic')
      return
    }
    await refresh()
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    pending.value = ''
  }
}

/** Open one of the published legal pages. The addresses live in the shared
 *  table and are resolved in main, so nothing here builds a URL. */
function openLegal(route: LegalRoute): void {
  void window.agentTeam?.openLegal(route)
}

/**
 * Remote-command notices, and everything else.
 *
 * One line per delivery is the right record and the wrong list: a busy day
 * pushes everything that needs somebody off the panel. Collapsed behind a
 * summary the record survives and the panel stays about the open questions.
 */
/**
 * Notices that are history, folded into one line per device.
 *
 * A remote command, a completed pairing and a first sighting are all receipts:
 * worth keeping, not worth a card each. Twenty of them push the four kinds that
 * are refusals-in-force off the panel, which is the one thing this list must
 * never do. Grouped by device because ten deliveries from one machine is one
 * fact about that machine, not ten.
 */
const LOG_KINDS = ['remote-command', 'device-pairing', 'device-first-seen']
const logNotices = computed(() => trustNotices.value.filter((n) => LOG_KINDS.includes(n.kind)))
const logByDevice = computed(() => {
  const rows = new Map<string, { key: string; label: string; count: number }>()
  for (const n of logNotices.value) {
    const id = n.deviceId
    const row = rows.get(id)
    if (row) {
      row.count += 1
      continue
    }
    rows.set(id, { key: n.key, label: n.deviceName || n.deviceId, count: 1 })
  }
  return [...rows.values()]
})
const standingNotices = computed(() =>
  trustNotices.value.filter((n) => !LOG_KINDS.includes(n.kind)),
)

/**
 * Notices that describe a refusal in force, as opposed to something that
 * happened.
 *
 * "This device changed its key" and "we paired" are the same shape in the data
 * and nothing about the row said which was which — so a refusal that is
 * blocking traffic right now sat in a list looking exactly like a receipt.
 */
const alertKinds = [
  'device-key-changed',
  'policy-unverified',
  'plaintext-refused',
  'member-changed',
]

/** Bring the pending card into view. The device list can say a machine is
 *  waiting on you; this is how it hands you over to the place that asks. The
 *  list is on the computers page and the card on the overview, folded into
 *  a banner until opened, so this goes there and opens it first. */
async function reviewPending(): Promise<void> {
  section.value = 'overview'
  needsOpen.value = true
  await nextTick()
  document.querySelector('.pending-card')?.scrollIntoView({
    behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches
      ? 'auto'
      : 'smooth',
    block: 'start',
  })
}

const devices = computed<NetworkDevice[]>(() => network.value?.devices ?? [])

/** The other computer's waiting code, with whether that computer is reachable. */
const recoveryElsewhere = computed<RecoveryElsewhere | null>(() => {
  const raw = recoveryElsewhereRaw.value
  if (!raw) return null
  const row = devices.value.find((d) => d.deviceId === raw.deviceId)
  return { ...raw, name: row?.deviceName || raw.name, online: row?.online === true }
})

/**
 * The server's caps on this account's own computers and phones; null when it
 * sends none, and then every page shows the plain counts it showed before.
 * A request to the server rather than a read of the cache, so it is not on the
 * poll: once when the window opens, and again when the number of computers in
 * the list changes (one was added or removed).
 */
const limits = ref<DeviceLimits | null>(null)
async function loadLimits(): Promise<void> {
  if (!signedIn.value) { limits.value = null; return }
  const resp = await props.backend.send('p2p.device_limits', {})
  const raw = (resp?.payload as { limits?: unknown } | undefined)?.limits
  limits.value = resp?.ok && raw && typeof raw === 'object' ? (raw as DeviceLimits) : null
}
watch(
  () => [props.open, signedIn.value, devices.value.length] as const,
  ([open]) => { if (open) void loadLimits() },
  { immediate: true },
)

/** Which section the tiles have narrowed the list to; '' is all three. */
const paneFilter = ref<PaneGroupKey | ''>('')

const paneQuery = ref('')

const accessRequests = computed<AccessRequest[]>(() => network.value?.accessRequests ?? [])
const blocked = computed<BlockedEntry[]>(() => network.value?.blocked ?? [])

/** Which knock is mid-decision, so a double click cannot act twice. */
const deciding = ref('')

/**
 * Act on one knock, then re-read.
 *
 * Every one of these writes the policy document, and the snapshot is what the
 * section is drawn from — so the refresh is not a nicety, it is how the row
 * leaves the screen. Failures keep the row: a rule that was not written must
 * not look like one that was.
 */
async function decide(key: string, type: string, args: Record<string, unknown>): Promise<void> {
  if (deciding.value) return
  deciding.value = key
  try {
    const resp = await props.backend.send(type, args)
    await loadNetwork()
    if (!resp.ok) error.value = resp.error?.message ?? t('account.err-generic')
    // KC3-1: a block refused before it reached the server (p2p-trust-store-full)
    // made nothing; one whose local copy was not saved is in force (fail closed).
    if (type === 'p2p.trust.block' && resp.error?.code === 'p2p-trust-store-full') error.value = t('settings.p2p.trust.block-full')
    if (type === 'p2p.trust.block' && resp.error?.code === 'P2P_BLOCK_NOT_SAVED_LOCALLY') error.value = t('settings.p2p.trust.block-not-saved')
    if (type === 'p2p.trust.block' && resp.error?.code === 'P2P_BLOCK_NOT_SAVED_LOCALLY_FULL') error.value = t('settings.p2p.trust.block-not-saved-full')
    if (type === 'p2p.access_requests.approve' && resp.error?.code === 'TRUST_UNAVAILABLE') error.value = t('settings.p2p.trust.approve-trust-unavailable')
  } catch {
    /* the row stays, and the next poll shows whatever is really true */
  } finally {
    deciding.value = ''
  }
}

async function approveRequest(req: AccessRequest): Promise<void> {
  await decide(
    req.key,
    'p2p.access_requests.approve',
    await withConfirmation('p2p.access_requests.approve', '', { key: req.key }, req.key),
  )
}

function dismissRequest(req: AccessRequest): void {
  void decide(req.key, 'p2p.access_requests.dismiss', { key: req.key })
}

async function blockPending(row: PendingDevice): Promise<void> {
  if (pending.value) return
  pending.value = row.deviceId
  try {
    const resp = await props.backend.send(
      'p2p.trust.block',
      await withConfirmation('p2p.trust.block', row.deviceId, { deviceId: row.deviceId }),
    )
    await loadNetwork()
    if (!resp.ok) error.value = resp.error?.message ?? t('account.err-generic')
    if (resp.error?.code === 'p2p-trust-store-full') error.value = t('settings.p2p.trust.block-full')
    if (resp.error?.code === 'P2P_BLOCK_NOT_SAVED_LOCALLY') error.value = t('settings.p2p.trust.block-not-saved')
    if (resp.error?.code === 'P2P_BLOCK_NOT_SAVED_LOCALLY_FULL') error.value = t('settings.p2p.trust.block-not-saved-full')
  } catch {
    /* the row stays, and the next poll shows whatever is really true */
  } finally {
    pending.value = ''
  }
}

function blockRequest(req: AccessRequest): void {
  void (async () =>
    decide(
      req.key,
      'p2p.trust.block',
      await withConfirmation('p2p.trust.block', req.deviceId, {
        deviceId: req.deviceId,
        deviceName: req.deviceName,
      }),
    ))()
}

function unblock(entry: BlockedEntry): void {
  void (async () =>
    decide(
      entry.deviceId || entry.memberId,
      'p2p.trust.unblock',
      await withConfirmation('p2p.trust.unblock', entry.deviceId, {
        deviceId: entry.deviceId,
        memberId: entry.memberId,
      }, entry.memberId),
    ))()
}

/** Turn a server error code into something a person can act on. */
/**
 * Turn a server error into something a person can act on.
 *
 * `where` matters for one code only: RATE_LIMITED now comes from two very
 * different places. Asking for another verification mail too soon is "a link
 * was just sent"; being throttled after repeated sign-in attempts is not, and
 * showing the mail sentence there would send the user looking through an inbox
 * for something nobody sent.
 */
function explain(
  error: { code?: string; message?: string; details?: Record<string, unknown> } | null | undefined,
  fallback: string,
  where: 'auth' | 'resend' = 'auth',
): string {
  const code = error?.code
  // The deployed server may predate account support, in which case it answers
  // UNKNOWN_TYPE. Showing that raw reads as "this dialog is broken".
  if (code === 'UNKNOWN_TYPE') return t('account.err-unsupported')
  if (code === 'EMAIL_TAKEN') return t('account.err-email-taken')
  if (code === 'AUTH_REJECTED') return t('account.err-rejected')
  if (code === 'LINK_OFFLINE') return t('account.err-offline')
  // The server owns the cooldown and the gate; both are answers to show, not
  // failures to retry.
  if (code === 'RATE_LIMITED') {
    if (where === 'resend') return t('settings.p2p.account.verify-rate-limited')
    // The server says how long it will keep refusing; "try again later" without
    // a number is the kind of message people retry against pointlessly.
    const seconds = Math.ceil(Number(error?.details?.retryAfterMs ?? 0) / 1000)
    return seconds > 0
      ? t('account.err-rate-limited', { seconds })
      : t('account.err-rate-limited-soon')
  }
  if (code === 'EMAIL_UNVERIFIED') return t('settings.p2p.account.verify-required')
  return fallback
}

async function submit(): Promise<void> {
  if (busy.value || !canSubmit.value) return
  busy.value = true
  error.value = ''
  try {
    let resp
    if (mode.value === 'token') {
      resp = await props.backend.send<{ status: LinkStatus }>('p2p.link.configure', { token: token.value })
    } else {
      const payload: Record<string, unknown> = { email: email.value, password: password.value }
      if (mode.value === 'register') {
      }
      resp = await props.backend.send<{ status: LinkStatus; account?: { emailVerified?: boolean } }>(
        `p2p.account.${mode.value}`,
        payload
      )
    }
    if (!resp.ok) {
      error.value = explain(resp.error, resp.error?.message ?? t('account.err-generic'))
      return
    }
    // The password has served its purpose the moment a token comes back.
    password.value = ''
    token.value = ''
    if (resp.payload?.status) status.value = resp.payload.status
    // A brand new account is never verified, and the mail has just gone out —
    // say so here rather than after the link has finished reconnecting.
    const account = (resp.payload as { account?: { emailVerified?: boolean } } | undefined)?.account
    if (account) { verifyPending.value = account.emailVerified !== true; resent.value = false }
    // 0.2.51: pages that use the Navide Cloud account (Marketplace developer, Testplace) follow it now.
    announceCloudSignIn()
    emit('changed')
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
  }
}

async function signOut(): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    // 0.2.51 S2: the Marketplace developer tokens belong to this Navide Cloud
    // account; revoke and forget them first (best effort, never blocks the sign-out).
    await window.agentTeam?.developer?.signOut?.().catch(() => undefined)
    // A pasted token has no account to log out of; clearing it is the same act.
    const resp = signedIn.value
      ? await props.backend.send<{ status: LinkStatus; revoked?: boolean }>('p2p.account.logout', {})
      : await props.backend.send<{ status: LinkStatus; revoked?: boolean }>('p2p.link.configure', { token: '' })
    if (!resp.ok) {
      error.value = resp.error?.message ?? t('account.err-generic')
      return
    }
    mode.value = 'login'
    verifyPending.value = false
    resent.value = false
    // The network belonged to the account that just left; showing its last
    // picture to whoever signs in next would be showing them someone else's
    // machines.
    pairingState.clear()
    if (resp.payload?.status) status.value = resp.payload.status
    // The server never heard it: this machine stays on the account until
    // another computer removes it, and the user may not be looking here.
    const stillOn = resp.payload?.revoked === false ? resp.payload.status?.logoutPending : null
    if (stillOn) {
      void window.agentTeam?.notify?.({
        title: t('account.logout-pending.title'),
        body: t('account.logout-pending.notify', { device: stillOn.deviceName }),
      })
    }
    emit('changed')
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
  }
}

/** Whether a re-sign is in flight, so a second click cannot stack. */
const signingPolicy = ref(false)
/** The re-sign had nothing to re-sign and signed the default instead — worth
 *  saying, because "nothing is allowed" is not what the button sounded like. */
const signedDefaultPolicy = ref(false)
/** Verbatim, under the button: a refusal to sign is the whole problem here, so
 *  paraphrasing it would remove the only clue to why. */
const policySignError = ref('')

/**
 * Sign this device's rules again, in place.
 *
 * The signature is over the document plus a counter this machine keeps, so
 * re-writing the same rules produces a new, verifiable signature — which is
 * exactly what the warning is asking for and why this needs no edit. The
 * document comes from the server's own copy rather than from anything cached
 * here: signing a stale document would replace the rules with older ones while
 * looking like it only fixed a signature.
 */
async function signPolicyNow(): Promise<void> {
  if (signingPolicy.value) return
  signingPolicy.value = true
  policySignError.value = ''
  signedDefaultPolicy.value = false
  try {
    const current = await props.backend.send<{ policy?: unknown }>('p2p.policy.get', {})
    const held = current.ok ? current.payload?.policy : null
    const usingDefault = !held || typeof held !== 'object' || Array.isArray(held)
    // A machine that has never had rules still has to be able to clear this,
    // and the only honest document to sign for it is the one that allows
    // nothing — the same default the server hands out at revision 0.
    const doc = usingDefault ? { version: 1, default: 'deny', rules: [] } : held
    const resp = await props.backend.send(
      'p2p.policy.set',
      await withConfirmation('p2p.policy.set', '', { policy: doc }, canonicalJson(doc)),
    )
    if (!resp.ok) {
      policySignError.value = resp.error?.message ?? t('account.err-generic')
      return
    }
    signedDefaultPolicy.value = usingDefault
    // The notice is cleared server-side by the write; this is what takes it off
    // the screen without waiting for the next poll.
    await refresh()
  } catch (err) {
    policySignError.value = err instanceof Error ? err.message : String(err)
  } finally {
    signingPolicy.value = false
  }
}

/** Whether a "check now" is in flight, so a second click cannot stack. */
const checking = ref(false)
/** A check came back still unverified — worth saying, because the button
 *  otherwise looks like it did nothing at all. */
const checkedStillPending = ref(false)

/**
 * Ask the server right now whether the address has been confirmed.
 *
 * The backend polls this every half minute and adopts a push when the server
 * sends one, so this changes nothing about what is eventually true. What it
 * changes is the person in front of a sentence that says "check your mail"
 * seconds after they did: without a way to ask, the only evidence available to
 * them is that clicking the link achieved nothing.
 */
async function checkVerification(): Promise<void> {
  if (checking.value) return
  checking.value = true
  error.value = ''
  checkedStillPending.value = false
  try {
    const resp = await props.backend.send<{ emailVerified: boolean }>(
      'p2p.account.check_verification',
      {}
    )
    if (!resp.ok) {
      error.value = explain(resp.error, resp.error?.message ?? t('account.err-generic'), 'resend')
      return
    }
    if (resp.payload?.emailVerified) {
      verifyPending.value = false
      resent.value = false
      // The card above reads from `status`, so it has to be re-read rather
      // than inferred: this only knows the one field.
      await loadStatus()
    } else {
      checkedStillPending.value = true
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    checking.value = false
  }
}

async function resendVerification(): Promise<void> {
  if (resending.value) return
  resending.value = true
  error.value = ''
  resent.value = false
  try {
    const resp = await props.backend.send<{ emailVerified: boolean; status?: LinkStatus }>(
      'p2p.account.resend_verification',
      {}
    )
    if (!resp.ok) {
      error.value = explain(resp.error, resp.error?.message ?? t('account.err-generic'), 'resend')
      return
    }
    if (resp.payload?.status) status.value = resp.payload.status
    // Already confirmed in a browser since this link signed in: no mail was
    // sent and there is nothing left to nag about.
    if (resp.payload?.emailVerified) verifyPending.value = false
    else resent.value = true
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    resending.value = false
  }
}

const canSubmit = computed(() => {
  if (busy.value) return false
  if (mode.value === 'token') return token.value.trim() !== ''
  return email.value.trim() !== '' && password.value !== ''
})

/** Holding a hand-pasted token: linked, but with no account to show. */
const tokenOnly = computed(() => !signedIn.value && Boolean(status.value?.hasToken))

/**
 * Which page of the signed-in window is showing.
 *
 * Kept for as long as the window stays open, so leaving a page and coming back
 * finds it where it was; every opening starts again from the overview unless
 * the caller named a page (a pairing prompt, an expired sign-in).
 */
function openingSection(): AccountSection {
  return isAccountSection(props.initialSection) ? props.initialSection : 'overview'
}
const section = ref<AccountSection>(openingSection())
/** The overview's waiting cards are folded into one line until asked for. */
const needsOpen = ref(false)
watch(() => props.initialSection, () => {
  if (props.open && isAccountSection(props.initialSection)) section.value = props.initialSection
})
/** A new page starts at its top, not wherever the last one was scrolled to. */
const scrollEl = ref<HTMLElement | null>(null)
watch(section, (next) => {
  if (scrollEl.value) scrollEl.value.scrollTop = 0
  if (next === 'phones') void loadWidgets()
})

/** Things on the overview that are waiting on somebody: the two kinds of
 *  question, the pairings in flight, and the refusals in force. */
const overviewCount = computed(
  () =>
    needsYouCount.value +
    pairings.value.length +
    standingNotices.value.filter((n) => alertKinds.includes(n.kind)).length,
)
/** Flagged on the account page until the address is confirmed. */
const securityAttention = computed(
  () => signedIn.value && (!verified.value || recovery.value !== null || recoveryElsewhereRaw.value !== null),
)

function onKeyDown(e: KeyboardEvent): void {
  if (e.key === 'Escape' && props.open) emit('close')
}

function startPolling(): void {
  stopPolling()
  void refresh()
  timer = setInterval(() => void refresh(), 3000)
}
function stopPolling(): void {
  if (timer) { clearInterval(timer); timer = null }
}

watch(() => props.open, (open) => {
  if (open) { error.value = ''; resent.value = false; section.value = openingSection(); needsOpen.value = false; recoveryAvailable.value = false; startPolling(); void loadPhones() } else stopPolling()
})

onMounted(() => {
  window.addEventListener('keydown', onKeyDown)
  if (props.open) { startPolling(); void loadPhones() }
  offPhones = props.backend.on('p2p.mobile.changed', () => { if (props.open) void loadPhones() })
})
onUnmounted(() => {
  window.removeEventListener('keydown', onKeyDown)
  stopPolling()
  offPhones?.()
})
</script>

<template>
  <div v-if="open" class="s-overlay nv-modal-overlay acct-overlay" @click.self="emit('close')">
    <div
      class="acct-modal nv-modal-shell"
      :class="{ 'acct-wide': signedIn || tokenOnly }"
      role="dialog"
      aria-modal="true"
      :aria-label="t('account.title')"
    >
      <button class="s-close" @click="emit('close')" :title="t('settings.p2p.close')">✕</button>

      <!-- Signed in, or holding a pasted token: two columns. The sidebar says
           who and whether the link is up and switches pages; each page is its
           own component, and everything they do comes back here, where the
           polling, the confirmations and the error line live. -->
      <div v-if="signedIn || tokenOnly" class="acct-layout">
        <AccountSidebar
          v-model:section="section"
          :signed-in="signedIn"
          :token-only="tokenOnly"
          :status="status"
          :verified="verified"
          :loaded="loaded"
          :state="state"
          :dot-class="dotClass"
          :busy="busy"
          :overview-count="overviewCount"
          :computers-count="network ? devices.length : null"
          :phones-count="shownPhoneCount"
          :security-attention="securityAttention"
          @sign-out="signOut"
          @open-legal="openLegal"
        />
        <div class="acct-main">
          <div ref="scrollEl" class="acct-scroll">
            <AccountOverview
              v-if="section === 'overview'"
              :phone-count="shownPhoneCount"
              :limits="limits"
              v-model:rebuild-armed="rebuildArmed"
              v-model:needs-open="needsOpen"
              :signed-in="signedIn"
              :status="status"
              :state="state"
              :dot-class="dotClass"
              :paused="paused"
              :link-ready="linkReady"
              :link-wait-reason="linkWaitReason"
              :link-error-plain="linkErrorPlain"
              :link-error-detail="linkErrorDetail"
              :link-retry-in="linkRetryIn"
              :pending="pending"
              :deciding="deciding"
              :pairings="pairings"
              :pairing-failures="pairingFailures"
              :trust-pending="trustPending"
              :access-requests="accessRequests"
              :needs-you-count="needsYouCount"
              :standing-notices="standingNotices"
              :alert-kinds="alertKinds"
              :signing-policy="signingPolicy"
              :signed-default-policy="signedDefaultPolicy"
              :policy-sign-error="policySignError"
              :verify-pending="verifyPending"
              :checking="checking"
              :resending="resending"
              :checked-still-pending="checkedStillPending"
              :resent="resent"
              :trust-journal-problem="trustJournalProblem"
              :trust-locked="trustLocked"
              :trust-full="trustFull"
              :trust-damaged="trustDamaged"
              :trust-locked-transient="trustLockedTransient"
              :rebuild-done="rebuildDone"
              :devices="devices"
              @answer-pairing="answerPairing"
              @dismiss-failure="pairingState.dismissFailure"
              @block-pending="blockPending"
              @defer-device="deferDevice"
              @approve-request="approveRequest"
              @dismiss-request="dismissRequest"
              @block-request="blockRequest"
              @dismiss-notice="dismissNotice"
              @sign-policy="signPolicyNow"
              @open-rules="emit('open-rules')"
              @check-verification="checkVerification"
              @resend-verification="resendVerification"
              @toggle-paused="togglePaused"
              @rebuild-trust="rebuildTrust"
            />
            <AccountComputers
              v-else-if="section === 'computers'"
              :limits="limits"
              v-model:pane-query="paneQuery"
              v-model:pane-filter="paneFilter"
              :signed-in="signedIn"
              :network="network"
              :network-unavailable="networkUnavailable"
              :read-failed="readFailed"
              :devices="devices"
              :trust-pending="trustPending"
              :blocked="blocked"
              :pending="pending"
              :deciding="deciding"
              :link-ready="linkReady"
              :link-wait-reason="linkWaitReason"
              :can-remove-computer="false"
              @start-pairing="startPairing"
              @review-pending="reviewPending"
              @unpair-device="unpairDevice"
              @unblock="unblock"
              @open-rules="emit('open-rules')"
              @remove-computer="openRemove"
            />
            <!-- The phone app's own section is passed in here; the widget
                 switch below it is the page's own. -->
            <!-- needs-recovery-code has no source yet: entering the code
                 needs a backend command that is still to come. -->
            <AccountPhones
              v-else-if="section === 'phones'"
              :widget-count="widgetCount"
              :needs-recovery-code="false"
              :limits="limits"
            >
              <MobileAppSection v-if="signedIn" :backend="backend" />
            </AccountPhones>
            <AccountSecurity
              v-else
              :signed-in="signedIn"
              :token-only="tokenOnly"
              :status="status"
              :verified="verified"
              :verify-pending="verifyPending"
              :copied-fingerprint="copiedFingerprint"
              :log-notices="logNotices"
              :log-by-device="logByDevice"
              :recovery="recovery"
              :recovery-elsewhere="recoveryElsewhere"
              :recovery-raced="recoveryRaced"
              :recovery-available="recoveryAvailable"
              :replace-busy="replaceBusy"
              :replace-error="replaceError"
              @copy-fingerprint="copyFingerprint"
              @dismiss-raced="recoveryRaced = false"
              @confirm-recovery="confirmRecovery"
              @enter-recovery="openRecoveryDialog"
              @replace-recovery="replaceRecovery"
            />

            <!-- Only when the sidebar has become a bar across the top: then
                 the way out is here, at the end of the page. -->
            <div class="acct-main-foot">
              <button class="btn ghost wide" :disabled="busy" @click="signOut">
                {{ t(tokenOnly ? 'settings.p2p.account.remove-token'
                               : 'settings.p2p.account.sign-out') }}
              </button>
              <span class="legal-row">
                <button class="legal-link" @click="openLegal('privacy')">{{ t('settings.p2p.legal-privacy') }}</button>
                <span aria-hidden="true">·</span>
                <button class="legal-link" @click="openLegal('boundaries')">{{ t('settings.p2p.legal-boundaries') }}</button>
              </span>
            </div>
          </div>
          <!-- Under the page rather than inside it: it is about the act
               somebody just performed, and it stays put when they switch pages. -->
          <p v-if="error" class="err acct-err">{{ error }}</p>
          <RemoveComputerDialog
            v-if="removeTarget"
            :device-name="deviceLabel(removeTarget)"
            phase="confirm"
            :error="removeError"
            @cancel="removeTarget = null"
            @confirm="removeComputer"
            @set-password="openPasswordReset"
          />
        </div>
      </div>

      <template v-else>
        <header class="acct-head">
          <span class="acct-mark" aria-hidden="true"><NavideCloudMark /></span>
          <div class="acct-head-text">
            <h1 class="acct-title">{{ t('account.title') }}</h1>
            <p class="tagline">{{ t('account.tagline') }}</p>
          </div>
        </header>

        <section class="body">
          <div class="tabs" role="tablist">
            <button
              v-for="m in (['login', 'register', 'token'] as const)"
              :key="m"
              type="button"
              role="tab"
              class="tab"
              :class="{ on: mode === m }"
              :aria-selected="mode === m"
              :disabled="busy"
              @click="mode = m; error = ''"
            >
              {{ t('settings.p2p.account.tab-' + m) }}
            </button>
          </div>

          <template v-if="mode === 'token'">
            <!-- Pasting a token directly: kept for machines that have no
                 account to sign in with (CI, servers). -->
            <label class="lbl" for="acct-token">{{ t('settings.p2p.token') }}</label>
            <input
              id="acct-token"
              v-model="token"
              type="password"
              spellcheck="false"
              autocomplete="off"
              :disabled="busy"
              :placeholder="t('settings.p2p.token-placeholder')"
              @keyup.enter="submit"
            />
            <p class="hint">{{ t('settings.p2p.token-hint') }}</p>
            <p class="hint" data-token-own-device>{{ t('settings.p2p.token-own-device') }}</p>
          </template>

          <template v-else>
            <label class="lbl" for="acct-email">{{ t('settings.p2p.account.email') }}</label>
            <input
              id="acct-email"
              v-model="email"
              type="email"
              autocomplete="username"
              spellcheck="false"
              :disabled="busy"
              placeholder="you@example.com"
            />

            <label class="lbl" for="acct-password">{{ t('settings.p2p.account.password') }}</label>
            <input
              id="acct-password"
              v-model="password"
              type="password"
              :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
              spellcheck="false"
              :disabled="busy"
              :placeholder="t('settings.p2p.account.password-placeholder')"
              @keyup.enter="submit"
            />

            <!-- A display name is not asked for: the server derives one from the
                 email when the field is absent (see accounts.ts), and it cannot be
                 changed later anyway, so a field here would only be a decision the
                 user cannot revisit. There used to be a network name beside it;
                 the identity convergence removed that concept from the server. -->
            <p v-if="mode === 'register'" class="hint">{{ t('settings.p2p.account.account-hint') }}</p>
          </template>

          <button class="btn wide" :disabled="!canSubmit" @click="submit">
            {{ t('settings.p2p.account.submit-' + mode) }}
          </button>
          <p v-if="mode === 'register'" class="hint">{{ t('account.no-recovery') }}</p>
          <div v-if="status?.logoutPending" class="logout-pending" role="status" data-logout-pending>
            <span class="lp-dot" aria-hidden="true"></span>
            <div>
              <p class="lp-title">{{ t('account.logout-pending.title') }}</p>
              <p class="lp-body">{{ t('account.logout-pending.body', { device: status.logoutPending.deviceName }) }}</p>
            </div>
          </div>
        </section>

        <footer class="acct-foot">
          <!-- One row: where the link stands on the left, what this window agrees
               to on the right. Two stacked lines with an underlined link read as a
               web page footer rather than as part of an app. -->
          <div class="foot-row">
            <p class="status">
              <span class="dot" :class="loaded ? dotClass : 'idle'"></span>
              {{ loaded ? t('settings.p2p.state-' + state) : t('settings.p2p.loading') }}
            </p>
            <!-- The addresses come from the shared table through preload; nothing
                 here assembles a URL. -->
            <span class="legal-row">
              <button class="legal-link" @click="openLegal('privacy')">{{ t('settings.p2p.legal-privacy') }}</button>
              <span aria-hidden="true">·</span>
              <button class="legal-link" @click="openLegal('boundaries')">{{ t('settings.p2p.legal-boundaries') }}</button>
            </span>
          </div>
          <!-- The error stays: it is about the act somebody just performed, and
               the footer is where the eye goes after pressing something. The
               link's own detail moved to the link card, where the link is. -->
          <p v-if="error" class="err">{{ error }}</p>
        </footer>
      </template>
      <RecoveryCodeDialog
        v-if="signedIn && recoveryDialog.open"
        :error="recoveryDialog.error"
        :busy="recoveryDialog.busy"
        @cancel="recoveryDialog.open = false"
        @submit="submitRecovery"
      />
    </div>
  </div>
</template>

<style>
/* Not scoped: the signed-in pages are child components (cloud/account/), and
   the cards, rows, pills and buttons they draw are the ones defined here. Every
   rule is anchored on .acct-modal instead, so none of it reaches past this
   window — and the extra class weighs what the scoping attribute did. */
/* Overlay and shell mirror SettingsModal's .s-overlay / .s-modal so the two
   dialogs read as one family; only the panel is narrower. */
.acct-overlay.s-overlay {
  position: fixed;
  inset: 0;
  background: var(--modal-backdrop);
  backdrop-filter: blur(var(--modal-backdrop-blur));
  -webkit-backdrop-filter: blur(var(--modal-backdrop-blur));
  /* The modal band, under the toast band the pairing prompt lives in. It was
     8000 against the prompt's 3000, so a pairing request — a question that
     expires in five minutes — was drawn behind this window and blurred by its
     own backdrop filter. A number picked to beat whatever was on screen at the
     time is the bug; the offset only keeps this above the other overlays it
     was already above. */
  z-index: calc(var(--z-modal) + 120);
  display: flex;
  align-items: center;
  justify-content: center;
  -webkit-app-region: no-drag;
}
.acct-modal {
  position: relative;
  background: var(--bg-base);
  color: var(--text-bright);
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-lg);
  width: min(440px, 92vw);
  max-height: 88vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  box-shadow: var(--shadow-modal);
  font-size: 13px;
  line-height: 1.6;
}
.acct-modal .s-close {
  position: absolute;
  top: 8px;
  right: 10px;
  z-index: 30;
  border: none;
  background: var(--bg-base);
  color: var(--text-secondary);
  font-size: var(--font-lg);
  cursor: pointer;
  padding: 4px 8px;
  border-radius: var(--radius-control);
  line-height: 1;
}
.acct-modal .s-close:hover { background: var(--bg-muted); color: var(--text-bright); }
.acct-modal .s-close:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 2px; }
/* Brand header. The mark is what names the feature — "Navide Cloud" is a new
   word for something the app already did, so the first screen that says it has
   to also show it. The tinted band is the only decorative surface in this
   dialog; everything below stays flat so the eye lands here first. */
.acct-modal .acct-head {
  display: flex;
  align-items: center;
  gap: 13px;
  padding: 22px 28px 16px;
  background:
    radial-gradient(120% 160% at 0% 0%, var(--accent-subtle) 0%, transparent 62%);
  border-bottom: 1px solid var(--border-muted);
}
.acct-modal .acct-mark {
  flex-shrink: 0;
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  border-radius: var(--radius-lg);
  border: 1px solid var(--accent-muted);
  background: var(--bg-subtle);
  color: var(--accent-fg);
  --nv-cloud-node-fill: var(--bg-subtle);
}
.acct-modal .acct-mark .nv-cloud-mark { width: 26px; height: 20px; }
.acct-modal .acct-head-text { min-width: 0; }
.acct-modal .acct-title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  color: var(--text-bright);
  letter-spacing: 0.01em;
}
.acct-modal .tagline { margin: 4px 0 0; font-size: 12px; color: var(--text-secondary); }
.acct-modal .body { padding: 4px 28px 0; overflow-y: auto; }
.acct-modal .tabs { display: flex; gap: 2px; margin: 0 0 12px; border-bottom: 1px solid var(--border-default); }
.acct-modal .tab {
  appearance: none; background: none; border: 0; border-bottom: 2px solid transparent;
  padding: 7px 12px; font-size: 12.5px; color: var(--text-secondary); cursor: pointer;
}
.acct-modal .tab.on { color: var(--text-bright); border-bottom-color: var(--accent-emphasis); font-weight: 500; }
.acct-modal .tab:hover:not(:disabled) { color: var(--text-bright); background: var(--bg-muted); border-radius: var(--radius-control); }
.acct-modal .tab:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: -2px; border-radius: var(--radius-control); }
.acct-modal .tab:disabled { opacity: 0.5; cursor: default; }
.acct-modal .lbl { display: block; font-size: 11.5px; color: var(--text-secondary); margin: 12px 0 5px; }
.acct-modal input {
  width: 100%; box-sizing: border-box;
  background: var(--bg-inset); border: 1px solid var(--border-default);
  border-radius: var(--radius-sm); padding: 8px 10px; color: inherit; font: inherit; font-size: 12.5px;
}
.acct-modal input:focus {
  outline: none; border-color: var(--accent-emphasis);
  box-shadow: 0 0 0 2px var(--accent-focus, rgba(31, 111, 235, 0.3));
}
.acct-modal .btn {
  appearance: none; border-radius: var(--radius-sm); padding: 9px 16px; font: inherit; font-size: 12.5px;
  font-weight: 500; cursor: pointer;
  background: var(--accent-emphasis); border: 1px solid var(--accent-emphasis); color: var(--text-on-emphasis);
}
.acct-modal .btn:not(:disabled) { transition: background var(--motion-fast, 120ms) var(--ease-out, ease-out), border-color var(--motion-fast, 120ms) var(--ease-out, ease-out), color var(--motion-fast, 120ms) var(--ease-out, ease-out); }
.acct-modal .btn:not(:disabled):hover { box-shadow: inset 0 0 0 1px var(--text-on-emphasis); }
.acct-modal .btn.ghost:not(:disabled):hover { background: var(--bg-muted); border-color: var(--border-strong); box-shadow: none; }
.acct-modal .btn:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 2px; }
.acct-modal .btn.ghost { background: transparent; border-color: var(--border-default); color: inherit; }
.acct-modal .btn.wide { display: block; width: 100%; margin-top: 18px; }
.acct-modal .btn:disabled { opacity: 0.5; cursor: default; }
.acct-modal .card {
  border: 1px solid var(--border-default); border-radius: var(--radius-md); padding: 4px 14px; margin-top: 8px; background: var(--bg-subtle);
}
.acct-modal .kv {
  display: flex; justify-content: space-between; gap: 12px; font-size: 12px;
  padding: 7px 0; border-bottom: 1px solid var(--border-muted);
}
.acct-modal .kv:last-child { border-bottom: 0; }
.acct-modal .kv span:first-child { color: var(--text-secondary); flex-shrink: 0; }
.acct-modal .mono { font-family: ui-monospace, Menlo, monospace; font-size: 11px; word-break: break-all; }
.acct-modal .hint { margin: 8px 0 0; font-size: 11.5px; color: var(--text-secondary); }
/* Amber, and on the address line itself. The tick beside a verified address is
   the same idea in the other direction, so they sit in the same place. */
.acct-modal .unverified {
  margin-left: 6px; padding: 1px 6px; border-radius: 999px;
  font-size: 11px; color: var(--attention-fg);
  border: 1px solid var(--attention-fg); opacity: 0.9;
}
.acct-modal .verify { display: flex; align-items: center; gap: 10px; margin-top: 10px; }
.acct-modal .verify .hint { margin: 0; flex: 1; }
/* One definition. It was declared twice with different padding; the later one
   won silently, so reading the first told you the opposite of what rendered. */
.acct-modal .btn.small { padding: 2px 10px; font-size: 12px; flex-shrink: 0; }
.acct-modal .tick { color: var(--success-fg); margin-left: 5px; }
/* Your network. Same card, same hint, same dot as the account block above —
   only the rows inside are new. */
.acct-modal .net { margin-top: 18px; }
.acct-modal .net-head { display: flex; align-items: baseline; gap: 10px; }
.acct-modal .net-head .net-title { flex: 1; }
.acct-modal .net-rules { margin-left: 0; }
.acct-modal .net-title { margin: 0; font-size: 11.5px; font-weight: 500; color: var(--text-secondary); }

/* Identity news, inside the account card. Separated by a hairline rather than
   by a heading: these lines are usually absent, and a heading over an empty
   region reads as a feature the user has to go and configure. */
.acct-modal .ident { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--border-muted); }
/* A left rule, not a colour on the text: these are already dense, and the one
   thing that has to be legible at a glance is which of them is a refusal. */
.acct-modal .req-alert { border-left: 2px solid var(--danger-fg); padding-left: 8px; }
.acct-modal .cmd-log { margin-top: 10px; font-size: 12px; color: var(--text-secondary); }
.acct-modal .cmd-log summary { cursor: pointer; }
.acct-modal .cmd-line { margin: 4px 0 0 14px; }
.acct-modal .ident-label {
  margin: 0 0 8px; font-size: var(--font-3xs); text-transform: uppercase;
  letter-spacing: 0.06em; color: var(--text-secondary);
}
.acct-modal .ident .req + .req { margin-top: 12px; }
/* Reserved height: the section is filled by a poll, and a box that grows from
   nothing moves the sign-out button out from under the pointer. */
.acct-modal .net-card { min-height: 62px; padding: 10px 14px; }
.acct-modal .net-note { margin: 0; }
.acct-modal .dev + .dev { margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--border-muted); }
/* One line, never two. `nowrap` on the container stops the items wrapping and
   on the text stops a long label breaking mid-row; what gives instead is the
   name, which truncates. */
.acct-modal .dev-head {
  display: flex; flex-wrap: nowrap; align-items: center; gap: 6px;
  font-size: 12px; white-space: nowrap;
}
/* The shared .dot carries a margin for the footer status line; here the flex gap does that job. */
.acct-modal .dev-head .dot { margin-right: 0; flex: none; }
/* The only element allowed to give up space, and the last one that should have
   to. `min-width: 0` is what lets it shrink at all — a flex item's floor is its
   content, so without it the name pushes the row wider and the pill wraps. */
.acct-modal .dev-name {
  flex: 1 1 auto; min-width: 0;
  color: var(--text-bright); font-size: 14px; font-weight: 500;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
/* One capsule shape for every pill. The trust pills were bare coloured text,
   which reads as prose rather than as a state. */
.acct-modal .dev-tag {
  padding: 1px 6px; border-radius: var(--radius-pill, 999px); font-size: var(--font-3xs);
  background: var(--bg-inset); color: var(--text-secondary); flex: none;
}
.acct-modal .dev-count { margin-left: auto; font-size: 11px; color: var(--text-secondary); flex-shrink: 0; }
/* Three numbers and the filter, in one control each. `aria-pressed` rather than
   a checked input: they are toggles over a list, not a form. */
.acct-modal .pane-tiles { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; margin-bottom: 8px; }
.acct-modal .pane-tile {
  display: block; text-align: left; cursor: pointer;
  padding: 6px 8px; border: 1px solid var(--border-muted); border-radius: var(--radius-md, 8px);
  background: var(--bg-inset); color: var(--text-primary);
  transition: border-color var(--motion-fast, 120ms) var(--ease-out, ease);
}
.acct-modal .pane-tile:hover { border-color: var(--border-default); }
.acct-modal .pane-tile.on { border-color: var(--accent-emphasis); background: var(--accent-subtle); }
.acct-modal .pane-tile .tile-n {
  display: block; font-size: 17px; font-weight: 600; line-height: 1.15;
  font-variant-numeric: tabular-nums; color: var(--text-bright);
}
.acct-modal .pane-tile.tile-running .tile-n { color: var(--success-fg); }
.acct-modal .pane-tile .tile-l {
  display: flex; align-items: center; font-size: var(--font-3xs); color: var(--text-secondary);
}
.acct-modal .pane-tile .tile-l .dot { width: 6px; height: 6px; margin-right: 5px; }
.acct-modal .pane-search { margin-bottom: 8px; }
/* Only the size. Background, border, radius and the focus ring come from this
   modal's own `input` rule above — a second set of values here is how one field
   ends up looking like it belongs to a different dialog. */
.acct-modal .pane-search-input { padding: 4px 8px; font-size: 11.5px; }
/* The section header is the status, which is why the rows below carry no pill. */
.acct-modal .grp-head {
  display: flex; align-items: center; gap: 6px; width: 100%; cursor: pointer;
  margin-top: 6px; padding: 2px 0 2px 2px; border: 0; background: none;
  font-size: 11.5px; color: var(--text-secondary); text-align: left;
}
.acct-modal .grp-head:hover .grp-name { color: var(--text-bright); }
.acct-modal .grp-caret { width: 9px; font-size: 9px; color: var(--text-secondary); flex: none; }
.acct-modal .grp-head .dot { margin-right: 0; }
.acct-modal .grp-name { flex: 1 1 auto; min-width: 0; font-weight: 500; }
.acct-modal .grp-count { flex: none; font-variant-numeric: tabular-nums; }
/* Same shape as the group caret so the two folds read as one mechanism. */
.acct-modal .dev-fold {
  width: 14px; padding: 0; border: 0; background: none; cursor: pointer;
  font-size: 9px; color: var(--text-secondary); flex: none;
}
.acct-modal .panes { list-style: none; margin: 2px 0 0; padding: 0; }
.acct-modal .pane {
  display: flex; align-items: center; gap: 8px; padding: 3px 0 3px 14px; font-size: 11.5px;
}
/* A caption on a boundary, not a row: it only appears where the workspace
   changes, and only in a section that spans more than one. */
.acct-modal .pane-wsrule {
  display: flex; align-items: center; gap: 8px; margin: 5px 0 1px; padding-left: 14px;
  font-size: var(--font-3xs); letter-spacing: 0.04em; text-transform: uppercase;
  color: var(--text-secondary);
}
.acct-modal .pane-wsrule::after { content: ''; flex: 1; height: 1px; background: var(--border-muted); }
.acct-modal .pane-agent { color: var(--text-secondary); flex-shrink: 0; }
/* The only element that may take the space it needs. It used to share the row
   with a workspace column repeated on every line and was clipped instead. */
.acct-modal .pane-name {
  flex: 1 1 auto; color: var(--text-bright); min-width: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.acct-modal .pane-time {
  flex: none; font-size: 11px; color: var(--text-secondary); font-variant-numeric: tabular-nums;
}
.acct-modal .pane-window {
  flex: none; padding: 0 5px; border-radius: var(--radius-pill, 999px); font-size: var(--font-3xs);
  border: 1px solid var(--border-muted); color: var(--text-secondary);
}
/* Search results only: there the row is out of its section, so the workspace
   and the device have to be said again. */
.acct-modal .panes.flat .pane-ws {
  color: var(--text-secondary); font-size: 11px; min-width: 0; flex: 0 1 auto;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
/* Capsule, like every other pill. This was the 4px square the report named. */
.acct-modal .pane-pill {
  flex-shrink: 0; padding: 1px 6px; border-radius: var(--radius-pill, 999px); font-size: var(--font-3xs);
  border: 1px solid transparent; background: var(--bg-inset); color: var(--text-secondary);
}
/* Three groups, so the eye sorts them before it reads them: solid means the
   pane wants something from you, hollow means it does not, red means it is
   broken. `awaiting` is the loud one on purpose — a pane holding a prompt open
   is the whole reason to look at another machine's list. */
.acct-modal .pane-pill.st-running { background: var(--success-fg); color: var(--text-on-emphasis); }
.acct-modal .pane-pill.st-awaiting { background: var(--attention-fg); color: var(--text-on-emphasis); }
/* `waiting` is the badge word for "not opened" — a restore placeholder, the
   quietest thing on the list. It wore the loud attention pill because the class
   was built from the raw wire word, where `waiting` means a live idle pane;
   both ends now read the same mapped word, so the colour matches the label. */
.acct-modal .pane-pill.st-waiting,
.acct-modal .pane-pill.st-idle,
.acct-modal .pane-pill.st-starting,
.acct-modal .pane-pill.st-disconnected { background: none; border-color: var(--border-default); }
.acct-modal .pane-pill.st-error,
.acct-modal .pane-pill.st-stopped,
.acct-modal .pane-pill.st-exited { background: none; border-color: var(--danger-fg); color: var(--danger-fg); }
/* A knock is a row that owes an answer, so it gets a little more room than a
   pane line and its own separator — the same card, one step louder. */
/* The switch row: one line that answers "is it on, what is it doing, and can
   I change that" without the eye having to travel. */
.acct-modal .link-card { margin-bottom: 10px; }
.acct-modal .link-row { display: flex; align-items: center; gap: 8px; }
.acct-modal .link-state { font-weight: 600; }
.acct-modal .link-btn { margin-left: auto; }
.acct-modal .link-kv { margin-top: 8px; }
.acct-modal .link-kv code { font-size: 11px; word-break: break-all; }
.acct-modal .dot.warn { background: var(--attention-fg); }
.acct-modal .danger-text { color: var(--danger-fg); }
/* Fingerprints sit in their own grid so the two halves line up character by
   character — the whole point is that a person can compare them. */
.acct-modal .fp { display: grid; grid-template-columns: auto 1fr; gap: 2px 10px; margin: 6px 0; font-size: 12px; }
.acct-modal .fp dt { color: var(--text-secondary); }
.acct-modal .fp dd { margin: 0; }
.acct-modal .fp code { font-size: 12px; letter-spacing: 0.04em; }
/* It sits between the connection card and the directory — the position the
   warning has to be read from — so it needs the same gap the connection card
   carries. Restored: the rule was written when the card moved there and was
   lost to a parallel edit before it reached any commit. */
.acct-modal .journal-card { margin-bottom: 10px; }
.acct-modal .locked-card { border-color: var(--danger-fg); margin-bottom: 10px; }
.acct-modal .req { padding: 8px 0; border-bottom: 1px solid var(--border-muted); }
.acct-modal .req:last-child { border-bottom: none; }
.acct-modal .req:first-child { padding-top: 0; }
.acct-modal .req-head { display: flex; align-items: baseline; gap: 8px; }
.acct-modal .req-what { margin: 3px 0 7px; font-size: 12px; color: var(--text-secondary); }
.acct-modal .req-acts { display: flex; gap: 6px; }
.acct-modal .btn.ghost.small.danger { color: var(--danger-fg); }
/* Where the machine is and what it has open, under the name. Small and muted:
   the fingerprint below is what the decision actually turns on. */
.acct-modal .pend-facts { margin: 6px 0 0; font-size: 12px; color: var(--text-secondary); }
.acct-modal .ok-text { color: var(--success-fg, var(--text-primary)); }
.acct-modal .muted-text { color: var(--text-secondary); }
.acct-modal .dev-tag.ts-local { background: var(--accent-subtle); color: var(--accent-fg); }
.acct-modal .dev-tag.ts-trusted { background: color-mix(in srgb, var(--success-fg) 12%, transparent); color: var(--success-fg); }
.acct-modal .dev-tag.ts-pending { background: var(--bg-muted); color: var(--text-secondary); }
.acct-modal .logout-pending {
  display: flex; align-items: flex-start; gap: 10px; margin-top: 14px; padding: 10px 12px;
  border: 1px solid color-mix(in srgb, var(--attention-fg) 55%, transparent); border-radius: var(--radius-md);
  background: var(--bg-base); font-size: 12.5px;
}
.acct-modal .lp-dot { width: 8px; height: 8px; flex: none; margin-top: 18px; border-radius: 50%; background: var(--attention-fg); }
.acct-modal .lp-title { margin: 0; font-weight: 600; color: var(--text-bright); }
.acct-modal .lp-body { margin: 2px 0 0; color: var(--text-secondary); line-height: 1.5; }
/* The stale mark gives way before the device name does in long languages. */
.acct-modal .dev-tag.ts-stale {
  background: var(--attention-subtle); color: var(--attention-fg);
  flex: 0 1 auto; min-width: 0; max-width: 40%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.acct-modal .dev-tag.ts-blocked { color: var(--danger-fg); }
.acct-modal .dev-tag.ts-revoked { color: var(--danger-fg); }
/* Another organization's machine, on the pairing and knock cards. */
.acct-modal .dev-tag.org-tag { color: var(--accent-fg, var(--text-bright)); align-self: flex-start; }
/* The organization line under a device's name, indented to the name. */
.acct-modal .dev-org { display: flex; min-width: 0; margin: 2px 0 0 30px; }
.acct-modal .dev-org .dev-tag.org-tag { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.acct-modal .org-facts { display: grid; grid-template-columns: auto 1fr; gap: 2px 10px; margin: 6px 0; padding: 6px 8px; font-size: 12px; border: 1px solid var(--border-muted); border-radius: 6px; }
.acct-modal .org-facts dt { color: var(--text-secondary); }
.acct-modal .org-facts dd { margin: 0; }
/* Secondary, so it is the first thing to give way when the row runs out of
   room — that is what the large shrink factor buys. The name has shrink 1 and
   is therefore the last thing clipped, which is the whole point: a row reading
   "M… · 38 minutes ago" tells you when something you cannot identify was last
   seen. */
.acct-modal .dev-meta {
  flex: 0 999 auto; min-width: 0;
  color: var(--text-secondary); font-size: 11.5px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
/* On a device row the pills sit right after the name, and the muted facts
   (online or last seen, pane count) take the rest of the line on the right.
   The name still shrinks last: its shrink is 1 against the facts' 999. */
.acct-modal .dev-head .dev-name { flex: 0 1 auto; }
.acct-modal .dev-head .dev-meta { margin-left: auto; text-align: right; }
.acct-modal .solo-guide { margin-top: 4px; }
.acct-modal .solo-title { margin: 10px 0 4px; font-size: 12px; color: var(--text-primary); font-weight: 500; }
.acct-modal .solo-steps {
  margin: 0; padding-left: 18px; font-size: 12px;
  color: var(--text-secondary); line-height: 1.6;
}
/* The row's one action, pushed to the far edge. Only ever one of them shows —
   a device is undecided or settled, not both — so the auto margin can live on
   the shared class rather than on each button. */
/* Secondary: a real outline, so it reads as something you press. It was a bare
   word with a transparent border, which on a row of text is indistinguishable
   from a label. */
.acct-modal .dev-review {
  flex: none;
  background: none; border: 1px solid var(--border-default); color: var(--text-secondary);
  font-size: 12px; padding: 2px 8px; border-radius: var(--radius-control, 6px);
  cursor: pointer;
}
.acct-modal .dev-review:hover { color: var(--text-primary); border-color: var(--border-strong, var(--border-default)); }
.acct-modal .dev-review:disabled { opacity: 0.5; cursor: default; }
/* Destructive, and quiet at rest: unpairing a settled device is the thing on
   this row you are least likely to have come for. Red only on hover, so the row
   does not look alarming for simply existing. */
.acct-modal .dev-undo { color: var(--text-muted, var(--text-secondary)); }
.acct-modal .dev-undo:hover { color: var(--danger-fg); border-color: var(--danger-fg); }
/* The pairing button used to be `btn ghost small`, which is a slightly larger
   shape than the other two actions on this row and read as the primary thing to
   do on every unpaired device. It now shares .dev-review with them: same
   padding, same size, same weight. The label went with it — "Pair with this
   device…" took the width of the row to say what one word says, and the full
   sentence lives in the tooltip where it costs nothing. */
/* The question the button opens, inside the row it is about. Indented to the
   name above it so it reads as that row saying something, not as a new item. */
/* Big, because it is read aloud across a desk or over a call — and because two
   people reading different digits is the failure this whole exchange exists to
   make visible. */
.acct-modal .pair-label {
  margin: 8px 0 0; font-size: var(--font-3xs); text-transform: uppercase;
  letter-spacing: 0.06em; color: var(--text-secondary);
}
.acct-modal .pair-step { display: inline-block; margin-bottom: 4px; }
.acct-modal .pair-code {
  margin: 2px 0 0; font-family: var(--font-mono, monospace);
  font-size: 22px; letter-spacing: 0.18em; color: var(--text-primary);
  user-select: text;
}
.acct-modal .dev-review:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 1px; }
/* The warning reads as one, and the button that acts on it is the only red
   thing on the card — so the eye lands on the cost before the control. */
.acct-modal .locked-warn { color: var(--danger-fg); line-height: 1.55; margin-top: 8px; }
.acct-modal .locked-acts { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.acct-modal .locked-go { color: var(--danger-fg); border-color: var(--danger-fg); }
.acct-modal .locked-go:hover { background: var(--danger-subtle); }
/* `st-not-opened` used to be here. The pill is now keyed on the badge word, and
   `not-opened` maps to `waiting` — the hollow rule above covers it. */
.acct-modal .status { display: flex; align-items: center; margin: 0; font-size: 12.5px; color: var(--text-secondary); }
.acct-modal .dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 7px; flex-shrink: 0; }
.acct-modal .dot.ok { background: var(--success-fg); }
.acct-modal .dot.err { background: var(--danger-fg); }
.acct-modal .dot.idle { background: var(--text-secondary); }
.acct-modal .detail { margin: 4px 0 0; font-size: var(--font-2xs); color: var(--text-secondary); word-break: break-all; }
/* Selectable, because the whole use of this line is being read or copied off
   this screen and typed on another. */
.acct-modal .fp-row { display: inline-flex; align-items: center; gap: 8px; }
.acct-modal .fp-value { user-select: text; letter-spacing: 0.06em; }
.acct-modal .fp-copy {
  background: none; border: 1px solid var(--border-default); border-radius: var(--radius-sm);
  padding: 1px 6px; font-size: 11px; color: var(--text-secondary); cursor: pointer;
}
.acct-modal .fp-copy:hover { color: var(--text-primary); }
.acct-modal .fp-copy:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 1px; }
.acct-modal .link-wait { margin: 0 0 10px; color: var(--attention-fg); }
.acct-modal .unverified-next { margin-left: 6px; font-size: 11px; color: var(--text-secondary); }
/* The transport's own words, quieter than the sentence explaining them: it is
   the identifying detail, not the thing to read first. */
.acct-modal .link-detail { display: block; margin-top: 2px; color: var(--text-secondary); word-break: break-word; }
.acct-modal .acct-foot { padding: 12px 28px; }
.acct-modal .foot-row { display: flex; align-items: center; gap: 10px; }
/* Right-aligned rather than on its own line: it is a footnote about this
   window, not an action, and stacking it made the footer look like a page. */
.acct-modal .legal-row { display: flex; align-items: center; gap: 6px; margin-left: auto;
             font-size: 12.5px; color: var(--text-secondary); }
.acct-modal .legal-link {
  background: none; border: 0; padding: 0; cursor: pointer;
  font: inherit; color: var(--text-secondary); text-decoration: none;
}
.acct-modal .legal-link:hover { color: var(--text-primary); text-decoration: underline; }
.acct-modal .legal-link:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 2px; }
.acct-modal .err { margin: 8px 0 0; font-size: 11.5px; color: var(--danger-fg); }

/* Signed in: two columns, wider and of a fixed height so switching pages does
   not resize the window under the pointer. The window is the container the
   narrow layout is measured against — the screen can be wide while the main
   window, and so this, is not. */
.acct-modal.acct-wide {
  width: min(780px, calc(100vw - 48px));
  height: min(600px, 88vh);
  container: acct / inline-size;
}
.acct-modal .acct-layout { display: flex; flex: 1; min-height: 0; }
/* The sidebar and the page scroll separately, so sign-out at the foot of the
   sidebar is reachable however short the window gets. */
.acct-modal .acct-main { display: flex; flex-direction: column; flex: 1; min-width: 0; min-height: 0; }
.acct-modal .acct-scroll { flex: 1; min-height: 0; overflow-y: auto; padding: 22px 28px 18px; }
.acct-modal .acct-err { flex: none; margin: 0; padding: 8px 28px 10px; border-top: 1px solid var(--border-muted); }
.acct-modal .page-title { margin: 0 0 2px; padding-right: 32px; font-size: 17px; font-weight: 600; color: var(--text-bright); }
.acct-modal .page-cap { margin-left: 10px; font-size: 12px; font-weight: 400; color: var(--text-secondary); }
.acct-modal .page-sub { margin: 0; font-size: 12px; color: var(--text-secondary); }
.acct-modal .page-sub + .link-wait { margin-top: 14px; }
.acct-modal .acct-main-foot { display: none; }

/* Too narrow for two columns: the sidebar becomes a bar across the top (its
   own rules, in AccountSidebar), only the page scrolls, and sign-out and the
   legal links move to the end of the page. */
@container acct (max-width: 679px) {
  .acct-modal .acct-layout { flex-direction: column; }
  .acct-modal .acct-scroll { padding: 16px 20px 18px; }
  .acct-modal .acct-err { padding: 8px 20px 10px; }
  .acct-modal .acct-main-foot { display: block; margin-top: 22px; padding-top: 4px; border-top: 1px solid var(--border-muted); }
  .acct-modal .acct-main-foot .legal-row { justify-content: center; margin: 10px 0 0; }
}
</style>
