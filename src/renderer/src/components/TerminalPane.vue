<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, onMounted, provide, ref, watch } from 'vue'
import { terminalFontSize, useTerminal, type ClipboardFailureReason } from '@navide/terminal'
import { agentProfileFor, agentUsesBracketedPaste, commandHasHiddenCharacters, formatWithheldCommandForDisplay, REMOTE_AGENT_KEY } from '@navide/plugin-shell'
import { useNotify, useTheme } from '@navide/plugin-ui/foundation'
import { useLocalizedConfirm } from '../composables/useLocalizedConfirm'
import type { TerminalDockPort } from '@navide/terminal'
import type { KeptRichInput } from '../platform/terminal/ports/terminalDock'
import type { useCliProfiles } from '../composables/useCliProfiles'
import { extractDropPaths, escapeDraggedPath, stabilizeDroppedPaths } from '../lib/drop'
import { CLI_CONTEXT_MIME, PANE_BATCH_MIME, PANE_ID_MIME, resolveCliDropSources, writeCliPaneDragPayload } from '@navide/terminal'
import type { MentionCandidate } from '@navide/terminal'
import { PLAN_REF_MIME, isPlanDrag, parsePlanRefPayload, type PlanDragRef } from '../lib/planDrag'
import { formatLoopTime } from '../lib/loopPrompt'
import { toastForPane } from '../lib/errorToastLedger'
import { PANE_STUCK_AFTER_MS } from '../lib/paneStuck'
import { atClaudeInputPrompt, onCursorMenu } from '../lib/paneAnswerKeys'
import type { StaleConfigPart } from '../lib/staleConfigPanes'
import PromptSkillPicker from './PromptSkillPicker.vue'
import { usePromptSkills } from '../composables/usePromptSkills'
import { castablePromptSkills } from '../lib/promptSkills'
import { paneStatusLabelText } from '../lib/paneStatusLabel'
import { VENDORS_REPORTING_INTERRUPT } from '../lib/agentMessaging'
import { cliName } from '../lib/helpCliFacts'
import { statusBadgeStyle } from '../composables/useStatusBadgePrefs'
import { setBatchDragImage } from '../lib/batchDragImage'
import { i18n } from '@navide/plugin-ui/foundation'
import { windowOutputLostNotice } from '../lib/windowOutputLostNotice'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { vIconTip } from '../lib/iconTip'
import { invokeCommand, isMacPlatform } from '@navide/plugin-ui/shared'
import RebuildIcon from './RebuildIcon.vue'
import UsageBadge from './UsageBadge.vue'
import ComposerChip from './ComposerChip.vue'
import RichModelChip from './RichModelChip.vue'
import ApiKeyPaneChip from './accounts/ApiKeyPaneChip.vue'
import RoutingChip from './RoutingChip.vue'
import type { TaskRouting } from '../lib/taskRouting'
import PaneChannelButton from './PaneChannelButton.vue'
import PaneGuardBadge from './PaneGuardBadge.vue'
import PaneFavoriteHeart from './PaneFavoriteHeart.vue'
import CliRiskPill from './CliRiskPill.vue'
import { dispatchedNodes, useCommanders } from '../composables/useCommanders'
import { commanderStateClass } from '../lib/commanderView'
import { cliRiskKey } from '../composables/useResourceUsage'
import { guardKey } from '../composables/useGuard'
import type { CliRiskAnalysisSpawn } from '../lib/cliRiskAnalysisPrompt'
import RestoredPanePlaceholder from './RestoredPanePlaceholder.vue'
import AgentControlPanel from './agent/AgentControlPanel.vue'
import RichOutputView from './RichOutputView.vue'
import ChangeRequestCard from './ChangeRequestCard.vue'
import NewerConversationCard from './NewerConversationCard.vue'
import type { PaneConversation } from '../lib/newerConversations'
import type { ChangeRequestActions, ChangeRequestEntry } from '../composables/useChangeRequests'
import { richViewPanes } from '../lib/richViewPanes'
import { richPaneState } from '../lib/richPaneState'
import { richTurnsKey } from '../composables/useRichTurns'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { locateTurnRows, rowForTurnIndex, turnIndexAtRow } from '../lib/richScrollAnchor'
import { RICH_OUTPUT_VENDORS } from '../lib/richTurns'
import { recordsScreenTurns } from '../lib/richScreenRecord'
import { agentConsoleKey } from '../composables/useAgentConsole'
import type { AgentPaneInfo } from '../lib/agentIdentity'
import type { Role } from '../data/roles'
import { roleDisplayLabel } from '../lib/roleLabel'
import type { SwitchPendingState } from '../lib/switchPendingPanes'
import { SSH_MCP_CLIS, SSH_TERMINAL, sshTargetLabel, type SshRemoteTarget } from '../composables/useSshRemotePrefs'
import { useSshReconnect } from '../composables/useSshReconnect'
import { clearSwitchInterrupted, switchInterruptedMark } from '../composables/useSwitchInterrupted'
import { accountCopiedMark, clearAccountCopied } from '../composables/useAccountCopied'
import { formatClock } from '../lib/schedulerJobs'
import {
  REMOTE_AGENT_LABELS,
  isRemoteAgentKey,
  isRemoteLoginDone,
  markRemoteLoginDone,
  type RemoteTarget,
} from '../composables/useRemoteDevcontainerPrefs'

interface Props {
  paneId: string
  title: string
  /** The title was written by the auto-namer, not the user — marked with a dot
   *  so a name you did not choose is recognisable at a glance. */
  autoNamed?: boolean
  subtitle?: string
  /** CLI vendor key (e.g. 'claude', 'codex') carried in the cli-context drag payload. */
  agentKey?: string
  /** Whether the CLI was launched with its permission-bypass flag; null when
   *  the vendor has none. 'off' shows a header chip, 'on' a status tooltip line. */
  permissionBypass?: 'on' | 'off' | null
  /** Vendor conversation id, distinct from useTerminal's backend PTY id. */
  cliSessionId?: string
  sessionHomeId?: string
  conversationLogPath?: string
  pipeTag?: string
  /** How cli_open_agent's category picked this pane's CLI; absent otherwise. */
  routing?: TaskRouting
  isCommander?: boolean
  isFocus?: boolean
  /** True when this pane is part of the multi-select set (Cmd/Ctrl/Shift-click
   *  on the header), so batch context-menu actions target it. */
  isSelected?: boolean
  /** Pane ids of the current multi-selection in pane order, or empty when fewer
   *  than two panes are selected. Dragging a pane that appears here drags the
   *  whole selection, matching the context menu's batch actions. */
  selectionBatchIds?: string[]
  /** True when this pane's agent is resume-capable — RENDERS the rebuild button
   *  (disabled until canRebuild), so the control is discoverable from spawn. */
  rebuildVisible?: boolean
  /** True when this pane has a resumable CLI session id on disk — ENABLES the
   *  rebuild button (re-spawns the pane via --resume to recover from render
   *  corruption). */
  canRebuild?: boolean
  /** True while App has a rebuild in flight for this pane's session — disables
   *  the rebuild button so a double-click cannot start a second kill/spawn. */
  rebuilding?: boolean
  isPreparing?: boolean
  preparingLabel?: string
  /** A cold-restored terminal is mounted but has not rendered its first PTY output yet. */
  restoring?: boolean
  /** Runtime-only LOOP badge state — lit after the loop prompt was injected. */
  loopActive?: boolean
  /** Inter-CLI messages still waiting to be delivered to this pane. */
  queuedMessages?: number
  /** Epoch ms of the scheduled session-limit auto-resume; set while the loop
   *  is paused waiting for the CLI quota to reset. */
  loopWaitUntil?: number | null
  /** Epoch ms of the heuristic quota-reset estimate (loop start + 5h Claude
   *  session window) shown on the running badge as an approximate time. */
  loopEstimateResetAt?: number | null
  /** The estimate is the account's weekly reset, not the 5-hour guess. */
  loopEstimateWeekly?: boolean
  /** Runtime-only login-expired badge — lit when the pane's CLI reported an
   *  expired login; clicking it asks App.vue to re-send the login command. */
  loginExpired?: boolean
  /** The pane's other conversations (lib/newerConversations): the badge, the
   *  card, and the "⋯" item. Undefined hides all three. Callbacks, not emits,
   *  for the reason given at openCliUpdate. */
  conversation?: PaneConversation
  /** Runtime-only: the pane's CLI has been up for minutes without ever
   *  reaching Navide's tool server (backend mcp_connect_watch). */
  mcpNeverConnected?: boolean
  /** Badge click: App.vue reconnects the pane (idle-only same-session rebuild).
   *  A callback, not an emit — the emits list is past what vue-tsc infers. */
  reconnectMcp?: () => void
  /** The sidebar's STOP for this pane (App.vue's interrupt), for the Formatted view. */
  stopPane?: () => void
  /** The agent CLI's non-zero exit code, shown as a badge while the pane is
   *  exited; null for a clean exit or a pane that never exited. */
  exitCode?: number | null
  /** When the pane went quiet mid-turn (App.vue's stuck poll); null when not
   *  stuck. */
  stuckSince?: number | null
  /** What this pane's CLI loaded at start that has changed since (MCP
   *  servers, skills); empty when nothing has. Clicking asks for a rebuild. */
  staleConfig?: StaleConfigPart[]
  /** This pane's CLI has a newer release (onboarding.update_notices); null
   *  when it has none. */
  updateAvailable?: { version: string; latest: string } | null
  /** The "update available" badge's click: App.vue opens this CLI's update
   *  in Settings, where it runs in a terminal the user can see. A callback,
   *  not an emit: one more emit overload is past what Vue's emit typing
   *  resolves, and every listener type on this component degrades to any. */
  openCliUpdate?: () => void
  /** The user muted this pane: no desktop notification and no sound from it.
   *  Shown as a 🔇 badge; clicking it asks App.vue to unmute. */
  muted?: boolean
  /** The user hearted this pane: it shows in the favorites tab. */
  favorite?: boolean
  /** The header heart's click. A callback, not an emit, for the reason
   *  openCliUpdate gives. */
  toggleFavorite?: () => void
  /** Read aloud is on in Settings: offer the 🔊 toggle that marks this pane. */
  readbackAvailable?: boolean
  /** This pane is marked 🔊: its done / needs-input notices are spoken. */
  readback?: boolean
  /** A readback line about this pane is being spoken right now. */
  readbackSpeaking?: boolean
  /** Runtime-only quota badge — lit while this pane's CLI has announced it is
   *  out of quota. `usageLimitUntil` is when it comes back, or null when no
   *  reset time could be resolved (the badge then says so instead of naming a
   *  time it does not know). Not clickable: nothing here can grant quota. */
  usageLimitHit?: boolean
  usageLimitUntil?: number | null
  /** Offer "switch account and resume" beside the quota badge. App.vue sets
   *  it only with the follow-switch flag on, for a pane that can move. */
  quotaSwitchOffered?: boolean
  /** Open the Switch CLI dialog for this pane, as the pane menu does. Set
   *  only where App.vue's paneCanSwitchCli offers it; the chips show then. */
  switchCli?: () => void
  /** Runtime-only continue affordance — lit when this pane came back from a
   *  restore with `--resume`: the CLI reloaded its transcript but is parked at
   *  the prompt, so whatever it was doing is never picked up on its own. */
  continueAvailable?: boolean
  /** Set when a restore withheld this pane's stored custom command: the original
   *  line, held so the pane can show the user what was not run and let them copy
   *  it. Shown, never run. Undefined hides the notice. */
  restoreWithheldCommand?: string
  /** The record-store check could not reach the store ('unknown'), so the notice
   *  offers a retry rather than treating the command as foreign. */
  restoreWithheldRetryable?: boolean
  /** A retry is in flight: the retry button is disabled while this is set. */
  restoreWithheldRetrying?: boolean
  /** Re-run the record-store check (App.vue retryWithheldCommand). Callback prop,
   *  like restoreWithheldDismiss. */
  restoreWithheldRetry?: () => void
  /** The user dismissed the withheld-command notice — App.vue clears the held
   *  command so the banner closes. A callback prop (like switchCli), not an
   *  emit, to keep the emits list — and the on* props it maps to — unchanged. */
  restoreWithheldDismiss?: () => void
  /** Set when a restore resumed this pane after the last quit cut its turn
   *  off: the Formatted view marks that turn. */
  relaunchInterrupted?: { resumedAt: number; continued: boolean }
  terminalPort: TerminalDockPort
  cliProfiles: ReturnType<typeof useCliProfiles>
  /** The CLI account this pane was started on (its restore pin). */
  profileId?: string
  /** The account its CLI was last reported on; a following pane has no profileId. */
  accountId?: string
  /** Whether this pane follows the account (moves with an account switch) or
   *  is fixed to its account's own config dir. Undefined hides the toggle:
   *  App.vue offers it only to claude panes once some account runs on its own
   *  config dir. A string, not a boolean: Vue reads an absent boolean prop as
   *  false. */
  accountFollow?: 'follow' | 'fixed'
  /** An account switch has not reached this pane yet (or stopped its
   *  background work); `press` acts on it. */
  switchPending?: { state: SwitchPendingState; account: string; press: () => void }
  workspacePath?: string
  /** Resolves the addresses offered by this pane's @-mention menu (self
   *  excluded), with the group and status words already translated by the host.
   *
   *  A getter rather than a ready-made array: building the list reads every
   *  pane's live status, and a plain prop would rebuild it on every render —
   *  once a second, for every pane, to feed a menu that is almost never open.
   *  Passing the resolver keeps the cost on the `@` keystroke that needs it. */
  mentionCandidates?: (paneId: string) => MentionCandidate[]
  /** Whether the layout currently shows this pane. Paged-out panes stay mounted
   *  (their terminals must survive), so the terminal uses this to skip
   *  display-only upkeep instead of running it for an invisible pane. */
  onScreen?: boolean
  /** Set for an agent pane (spec kind 'agent'; plan agent-0-2-40_78e071): the
   *  header shows the identity, the control panel sits on the right, and the
   *  CLI-only chips (loop, login, quota, account) are left out. Undefined for
   *  every CLI pane, which renders exactly as before. */
  agent?: AgentPaneInfo
  /** Set for a remote container pane (Settings → Experimental → Remote
   *  container panes): its CLI runs over ssh inside this container. The header
   *  names the target, the account controls give way to a disabled chip, and
   *  an exited CLI gets a reconnect banner. Undefined for every local pane,
   *  which renders exactly as before. */
  remote?: RemoteTarget
  /** Banner "Reconnect": App.vue respawns this pane against the same
   *  container. Callbacks, not emits, for the reason given at openCliUpdate. */
  remoteReconnect?: () => void
  /** Banner "Close pane": App.vue's ordinary close path. */
  remoteClosePane?: () => void
  /** Set for an SSH Remote pane: its shell or CLI (`cli`) runs on this host. */
  sshRemote?: SshRemoteTarget
  /** The SSH CLI pane could not resume its conversation and started fresh. */
  sshResumeMissed?: boolean
  /** Dismisses that notice. */
  sshResumeMissedDismiss?: () => void
  /** That pane's last exit code; 255 means ssh lost the link. */
  sshExitCode?: number | null
  /** Checks the host and respawns the pane: null on success, else the reason. */
  sshReconnect?: () => Promise<string | null>
  /** The pane's role ('' = none) and the roles registry, for the header's
   *  role picker. */
  roleKey?: string
  /** The header's "Ask several" button (arena answer mode, plan c2c210);
   *  undefined hides it. A callback, not an emit, for the reason given at
   *  openCliUpdate. */
  askSeveral?: () => void
  roles?: Role[]
  /** Role picker pick: App.vue sets, persists and injects the role ('' clears
   *  it). Undefined hides the picker. A callback, not an emit, for the reason
   *  given at openCliUpdate. */
  setRole?: (roleKey: string) => void
  /** Changes this pane's agent asked to make, waiting for the user (App.vue
   *  passes them only while this pane is on screen). Callbacks, not emits,
   *  for the reason given at openCliUpdate. */
  changeRequests?: ChangeRequestEntry[]
  changeRequestActions?: ChangeRequestActions
}

const props = defineProps<Props>()
const cliRisk = inject(cliRiskKey, null)
// The commander that dispatched this pane, with Navide's detected state (0.2.51).
const commanders = useCommanders()
const commanderMark = computed(() => commanders.paneMarks.value.get(props.paneId) ?? null)
// The commander this pane is the body of (second batch): a chip and an
// identity row that open its settings drawer.
const commanderBody = computed(() => {
  const id = commanders.bodyPanes.value.get(props.paneId)
  return id ? commanders.byId(id) : null
})
function openDispatchCard(ev: MouseEvent): void {
  const r = (ev.currentTarget as HTMLElement).getBoundingClientRect()
  commanders.openDispatchCard(props.paneId, { x: r.left, y: r.bottom + 4 })
}
const emit = defineEmits<{
  (e: 'set-focus', ev?: MouseEvent): void
  (e: 'minimize'): void
  (e: 'toggle-mute'): void
  (e: 'toggle-readback'): void
  (e: 'rebuild'): void
  (e: 'rebuild-clean'): void
  /** Restart was pressed: onto its conversation (`resumes`) or anew. `refused`:
   *  on a folder they had said no to. */
  (e: 'restart', resumes: boolean, refused: boolean): void
  (e: 'rename', name: string): void
  (e: 'context-menu', ev: MouseEvent): void
  (e: 'reorder-drop', draggedPaneId: string): void
  /** CLI pane(s) were dropped onto this pane's terminal area — App.vue pastes
   *  each source pane's recent output into this pane's input prompt, in order.
   *  More than one id when a multi-selection was dragged. */
  (e: 'cli-context-drop', sourcePaneIds: string[]): void
  /** A plan document was dropped onto this pane's terminal area — App.vue
   *  pastes the plan goal + execution instruction into this pane's input. */
  (e: 'plan-drop', ref: PlanDragRef): void
  /** Loop button clicked — App.vue injects the loop prompt or clears the badge.
   *  `skillId` is set only when the cast came from the skill picker; a plain
   *  click still emits with no argument and keeps its original meaning. */
  (e: 'toggle-loop', skillId?: string): void
  /** Waiting badge clicked — App.vue injects the resume prompt immediately
   *  instead of waiting for the scheduled quota reset. */
  (e: 'loop-resume-now'): void
  /** Login-expired badge clicked — App.vue sends the CLI's login command into
   *  this pane and clears the badge. Or the newer-conversation badge clicked:
   *  on one line, as Vue's types fail on more signatures than these. */
  (e: 'fix-login' | 'session-drift'): void
  /** Quota badge clicked and the confirm accepted — App.vue clears the pane's
   *  quota flag and resumes a loop that was parked on that limit. */
  (e: 'usage-limit-dismiss'): void
  /** Quota switch button clicked — App.vue asks which account to resume on. */
  (e: 'quota-switch-account'): void
  /** Continue button clicked on a resumed pane — App.vue injects the resume
   *  prompt once so the interrupted work carries on. */
  (e: 'continue-resume'): void
  /** The user typed into a STOPped pane (Enter/printable), taking over — App.vue
   *  clears + un-persists the STOP badge. */
  (e: 'user-resume'): void
  /** An @-mention was completed in this pane's terminal — App.vue records the
   *  chosen addresses so the menu can offer them first next time. */
  (e: 'mention-pick', addresses: string[]): void
  (e: 'first-output'): void
  /** This pane's PTY did not survive a backend outage — App.vue resumes the
   *  CLI session so the conversation continues instead of leaving a dead pane. */
  (e: 'pty-lost'): void
  /** Flip accountFollow; App.vue owns the flag. */
  (e: 'toggle-account-follow'): void
}>()
const containerRef = ref<HTMLElement | null>(null)
const isDragOver = ref(false)
/** Hovering a CLI pane over this terminal (context share), not files (path insert). */
const isCliDragOver = ref(false)
/** Hovering a plan document over this terminal (plan goal inject). */
const isPlanDragOver = ref(false)

// Inline title rename — double-click the header title to edit, Enter/blur to
// commit, Escape to cancel. The committed name bubbles up as a 'rename' event.
const editingTitle = ref(false)
const titleDraft = ref('')
const titleInput = ref<HTMLInputElement | null>(null)
let _cancelledTitle = false

async function startTitleEdit(): Promise<void> {
  _cancelledTitle = false
  titleDraft.value = props.title
  editingTitle.value = true
  await nextTick()
  titleInput.value?.select()
}

function commitTitleEdit(): void {
  if (_cancelledTitle) return
  editingTitle.value = false
  emit('rename', titleDraft.value.trim())
}

function onTitleKeydown(e: KeyboardEvent): void {
  if (e.key === 'Enter') { e.preventDefault(); commitTitleEdit() }
  if (e.key === 'Escape') { e.preventDefault(); _cancelledTitle = true; editingTitle.value = false }
}

const { toast: notifyToast } = useNotify()
const notifyConfirm = useLocalizedConfirm()

// How urgent each clipboard failure is. "Try again in a moment" is not the same
// news as "this pane is dead" or "the copy you think you made did not happen".
const CLIPBOARD_TOAST_TYPE: Record<ClipboardFailureReason, 'info' | 'error'> = {
  empty: 'info',
  preparing: 'info',
  'no-session': 'error',
  'image-failed': 'error',
  'copy-failed': 'error',
  'send-failed': 'error',
  'send-failed-all': 'error',
  'copy-mouse-captured': 'info',
  'copy-no-selection': 'info',
}
// These repeat easily — ⌘V a few times while a pane starts and every press
// reports — and useNotify has no dedupe of its own, so identical toasts would
// stack up to its cap. One per reason per few seconds says as much.
const CLIPBOARD_TOAST_GAP_MS = 3000
const lastClipboardToastAt = new Map<ClipboardFailureReason, number>()

function onClipboardFailure(reason: ClipboardFailureReason, chars: number): void {
  const now = Date.now()
  if (now - (lastClipboardToastAt.get(reason) ?? 0) < CLIPBOARD_TOAST_GAP_MS) return
  lastClipboardToastAt.set(reason, now)
  // The pane name is in the message because the toast is global: with several
  // panes open, "paste dropped" alone does not say which one ignored you.
  notifyToast(
    i18n.global.t(`pane.terminal.clipboard-${reason}`, { pane: props.title, chars }),
    { type: CLIPBOARD_TOAST_TYPE[reason] }
  )
}

function onOutputLost(): void {
  windowOutputLostNotice.note(props.title || props.paneId)
}

function onOpenFileFailure(filepath: string): void {
  notifyToast(i18n.global.t('pane.terminal.open-file-failed', { file: filepath }), {
    type: 'error', report: { key: 'pane.terminal.open-file-failed' }
  })
}

/** The pane's CLI by name, as the Switch CLI chip shows it. */
const cliLabel = computed(() => {
  const spec = agentProfileFor(props.agentKey)
  return spec ? cliName(spec) : (props.agentKey ?? '')
})

function onUnofficialCli(): void {
  const spec = agentProfileFor(props.agentKey)
  const cli = spec ? cliName(spec) : (props.agentKey ?? '')
  toastForPane(props.paneId, () => notifyToast(i18n.global.t('pane.terminal.unofficial-cli', { pane: props.title, cli }), {
    type: 'error', report: { key: 'pane.terminal.unofficial-cli' }
  }))
}

// A startup that failed, in the user's words; any other failure keeps the
// backend's message.
const STARTUP_FAILURE_KEYS: Record<string, string> = {
  not_found: 'pane.terminal.startup-not-found',
  busy: 'pane.terminal.startup-busy',
}

function describeStartupFailure(reason: string, details: Record<string, unknown> = {}): string | undefined {
  const spec = agentProfileFor(props.agentKey)
  const cli = spec ? cliName(spec) : (props.agentKey ?? '')
  const key = STARTUP_FAILURE_KEYS[reason]
  if (key) return i18n.global.t(key, { cli })
  // The CLI started and died at once: an exit code or signal and its uptime
  // come with it (create's early death, a fast terminal.exit).
  if (typeof details.uptime_ms !== 'number') return undefined
  if (typeof details.signal === 'string' && details.signal) {
    return i18n.global.t('pane.terminal.startup-signaled', { cli, signal: details.signal })
  }
  const code = details.exit_code
  if (typeof code !== 'number') return undefined
  return i18n.global.t('pane.terminal.startup-exited', { cli, code })
}

const terminal = useTerminal(props.paneId, props.terminalPort, {
  workspacePath: props.workspacePath,
  onClear: () => emit('rebuild-clean'),
  onUserResume: () => emit('user-resume'),
  reportsInterrupt: () => VENDORS_REPORTING_INTERRUPT.has(props.agentKey ?? ''),
  mentionCandidates: () => props.mentionCandidates?.(props.paneId) ?? [],
  onMentionPick: (addresses) => emit('mention-pick', addresses),
  onScreen: () => props.onScreen ?? true,
  onFirstOutput: () => emit('first-output'),
  onClipboardFailure,
  onOpenFileFailure,
  onUnofficialCli,
  onOutputLost,
  describeStartupFailure,
  onPtyLostWhileDisconnected: () => emit('pty-lost'),
  // A remote pane's key is 'remote'; its PTY carries the TUI of the CLI run
  // in the container or on the SSH host, so paste, Shift+Enter and snapshots
  // follow that CLI.
  agentProfileFor: (key) => agentProfileFor(
    key === REMOTE_AGENT_KEY ? (props.remote?.cli ?? props.sshRemote?.cli ?? key) : key),
})
// A CLI taken back after a window reload is not reported again: the reattach names its account.
const runsOnAccount = computed(() => terminal.attachedProfileId?.value || props.accountId || props.profileId)
// Reattached terminals can keep the backend's old pane id. Actions must use
// that same backend-owned identity, just like the resource usage projection.
const cliRiskPaneId = computed(() => cliRisk?.paneIdByKey.value.get(terminal.sessionId.value) ?? props.paneId)
const cliRiskState = computed(() => cliRisk?.cliRisksByPaneId.value.get(cliRiskPaneId.value))
/** Spawns the "Analyze with CLI" pane through the same command MCP ui_invoke uses. */
const spawnCliRiskAnalysis: CliRiskAnalysisSpawn = (request) => invokeCommand('ui.pane.create', { ...request, byUser: true })
const { theme } = useTheme()
watch(theme, () => terminal.updateXtermTheme())

/**
 * The banner text while the backend is unreachable, or '' when there is
 * nothing to say.
 *
 * Only panes holding a PTY get it: a pane that never spawned has no work to
 * lose, and the boot overlay already owns the initial start. The three
 * messages are genuinely different situations — a transient reconnect, a
 * crashed backend being respawned within its budget, and a backend that gave
 * up for good — and the status bar's old single "connecting…" for all three is
 * what made a dead backend look like a slow one.
 */
const disconnectedNotice = computed<string>(() => {
  // Optional-chained throughout, like the rest of this file: the pane's tests
  // stub both useTerminal and the backend with partial objects.
  const status = props.terminalPort?.status?.value
  if (!status || status === 'connected') return ''
  // Which panes have something at stake: one holding a PTY ('running'), and one
  // mid-spawn ('starting'), whose keystrokes the input guard is already
  // refusing — leaving that one silent was the worse half, since the user got
  // no feedback at all for keys that went nowhere. A pane that exited or never
  // spawned has nothing the outage can take, and telling it "typing is paused"
  // promises a connection it is not waiting for.
  //
  // sessionId is the wrong test: it is assigned once and never cleared (not by
  // cleanupSession, not on exit), so it stays truthy on a pane whose CLI ended
  // long ago.
  const paneStatus = terminal.status?.value
  if (paneStatus !== 'running' && paneStatus !== 'starting') return ''
  const auto = props.terminalPort?.autoRestart?.value
  if (auto) {
    return i18n.global.t('pane.terminal.backend-restarting', { attempt: auto.attempt, max: auto.max })
  }
  if (status === 'error') return i18n.global.t('pane.terminal.backend-unavailable')
  return i18n.global.t('pane.terminal.backend-reconnecting')
})

watch(() => props.isPreparing, (isPrep) => {
  if (terminal.setDisableStdin) {
    terminal.setDisableStdin(!!isPrep)
  }
}, { immediate: true })

// RUNNING vs IDLE is derived inside useTerminal from the pane's own clean
// output, with hysteresis: a sustained burst enters RUNNING, and only a long
// clean silence leaves it. Two authoritative CLI signals are routed here by
// App.vue: turn_complete (markTurnComplete) drops to idle early, and Claude's
// Notification hook (markNeedsInput) raises AWAITING, which the PTY stream
// alone cannot tell apart from a finished turn.
const displayStatus = terminal.displayStatus
const SWITCH_PENDING_TEXT: Record<SwitchPendingState, string> = {
  queued: 'cli-account.pending-queued',
  'waiting-turn': 'cli-account.pending-turn',
  background: 'cli-account.pending-background',
  'needs-user': 'cli-account.pending-needs-user',
  failed: 'cli-account.pending-failed',
  'no-resume': 'cli-account.pending-no-resume',
  'newer-conversation': 'cli-account.pending-newer-conversation',
  'background-stopped': 'cli-account.pending-background-stopped',
}

// 'idle' and 'awaiting' both look like a quiet pane but mean opposite things —
// done versus blocked on you — so each explains itself on hover. The badge no
// longer separates a permission prompt from a question, but the tooltip still
// names which one it is: the distinction is not worth a second badge, and is
// worth a sentence once someone stops to ask. The rest are self-evident from
// the badge text.
// The badge text itself comes from paneStatusLabel, shared with the sidebar and
// the agent overview. It used to print the raw status word with 'awaiting' and
// 'stopped' as hand-made exceptions, which is how one pane ended up reading
// "RUNNING" here and "執行中" in the overview at the same moment.
const statusBadgeText = computed<string>(() => paneStatusLabelText(displayStatus.value))

// Only a status the user recoloured carries inline variables; the rest are left
// to the [data-status] rules below, unchanged.
const statusBadgeVars = computed(() => statusBadgeStyle(displayStatus.value))

const statusTooltipKey = computed<string>(() => {
  if (displayStatus.value === 'idle') return 'pane.terminal.idle-status-tooltip'
  if (displayStatus.value === 'awaiting') {
    return terminal.awaitingKind.value === 'question'
      ? 'pane.terminal.question-status-tooltip'
      : 'pane.terminal.awaiting-status-tooltip'
  }
  return ''
})

// The continue affordance is deliberately narrow: it appears only at a genuine
// interruption — the pane came back from a restore with its transcript
// reloaded, the CLI is parked and idle, and the user has not touched it since.
// A plain finished turn is NOT an interruption; showing it there would put a
// button under every pane after every reply. The first keystroke retires it for
// good (the user took over), as does an active loop (already driving the pane).
// An account switch restarted this pane mid-turn (plan fb667e); dismissed by a click.
const switchInterrupted = computed(() => switchInterruptedMark(props.paneId))
const accountCopied = computed(() => accountCopiedMark(props.paneId))

const showContinueButton = computed<boolean>(
  () =>
    !!props.continueAvailable &&
    !props.loopActive &&
    !props.restoring &&
    displayStatus.value === 'idle' &&
    (terminal.lastUserKeyAt?.value ?? 0) === 0
)

// A restore withheld this pane's stored command: show it so the user knows what
// was not run, and let them copy the original. Shown, never run — so this is a
// plain banner (same pane-level placement as the disconnected/spawn banners),
// not an input affordance, and it is not gated by the pane's surface so every
// pane kind (plain terminal and every CLI vendor) shows it the same way.
const showWithheldCommand = computed<boolean>(() => !!props.restoreWithheldCommand)
// A store that could not be reached ('unknown') reads as "couldn't check, retry",
// not the foreign-command note.
const withheldNoteKey = computed<string>(() =>
  props.restoreWithheldRetryable ? 'pane.restoreWithheld.note-retry' : 'pane.restoreWithheld.note'
)
const withheldCommandDisplay = computed<string>(() =>
  props.restoreWithheldCommand ? formatWithheldCommandForDisplay(props.restoreWithheldCommand) : ''
)

async function copyWithheldCommand(): Promise<void> {
  const command = props.restoreWithheldCommand
  if (!command) return
  try {
    await navigator.clipboard.writeText(command)
    // The copy is the original line. If it carries hidden/control characters
    // (invisible, or auto-running on paste), warn rather than report a plain copy.
    const key = commandHasHiddenCharacters(command)
      ? 'pane.restoreWithheld.copied-warning'
      : 'pane.restoreWithheld.copied'
    notifyToast(i18n.global.t(key), { type: commandHasHiddenCharacters(command) ? 'error' : 'info' })
  } catch {
    notifyToast(i18n.global.t('pane.restoreWithheld.copy-failed'), { type: 'error' })
  }
}

// ── Remote container pane ────────────────────────────────────────────────────
const remoteCliLabel = computed<string>(() => {
  const key = props.remote?.cli ?? ''
  return isRemoteAgentKey(key) ? REMOTE_AGENT_LABELS[key] : key
})

// The sign-in card: the container has its own CLI login, which Navide never
// copies there. Shown by itself on the first open of each host + container +
// CLI until dismissed, and reopened from the remote badge. For claude, opening
// it types `/login` into the prompt once the CLI is at it — never Enter: the
// user submits it.
const loginCardOpen = ref(false)
const loginStepsOpen = ref(false)
let loginPrefillPending = false

function tryLoginPrefill(): void {
  if (!loginPrefillPending || terminal.liveStatus?.value !== 'idle') return
  // Typed only at the input prompt. A fresh container opens on Claude Code's
  // first-run setup (text style, sign-in method), which also reads as idle:
  // typed there, /login lands on the menu and Enter picks a theme. That setup
  // signs in by itself, so a menu drops the prefill and the card's steps say
  // to follow the setup; any other screen (still drawing) keeps waiting.
  const screen = terminal.readVisibleScreen?.() ?? ''
  if (!atClaudeInputPrompt(screen)) {
    if (onCursorMenu(screen)) loginPrefillPending = false
    return
  }
  if (terminal.pasteText('/login')) loginPrefillPending = false
}

function openLoginCard(withSteps: boolean): void {
  loginCardOpen.value = true
  loginStepsOpen.value = withSteps
  loginPrefillPending = props.remote?.cli === 'claude'
  tryLoginPrefill()
}

function dismissLoginCard(): void {
  loginCardOpen.value = false
  loginPrefillPending = false
  if (props.remote) markRemoteLoginDone(props.remote.host, props.remote.container, props.remote.cli)
}

watch(() => terminal.liveStatus?.value, tryLoginPrefill)
// A set-up container goes idle before Claude Code has drawn its prompt and
// then only repaints, so idle never changes again: output arriving while the
// prefill waits re-checks the screen once xterm has drawn it.
let loginPrefillRecheck: ReturnType<typeof setTimeout> | null = null
watch(() => terminal.lastRawActivityAt?.value, () => {
  if (!loginPrefillPending || loginPrefillRecheck) return
  loginPrefillRecheck = setTimeout(() => { loginPrefillRecheck = null; tryLoginPrefill() }, 250)
})
onBeforeUnmount(() => { if (loginPrefillRecheck) clearTimeout(loginPrefillRecheck) })

if (props.remote && !isRemoteLoginDone(props.remote.host, props.remote.container, props.remote.cli)) {
  openLoginCard(false)
}

// Disconnect banner: a remote CLI that ended is usually a dropped ssh link, so
// the pane offers to reconnect to the same container. Local panes are not
// affected — their exit stays the exit badge it always was.
const remoteDownAt = ref<number | null>(null)
const remoteNow = ref(Date.now())
let remoteTick: ReturnType<typeof setInterval> | null = null

watch(
  () => !!props.remote && (displayStatus.value === 'exited' || displayStatus.value === 'error'),
  (down) => {
    if (remoteTick) clearInterval(remoteTick)
    remoteTick = null
    remoteDownAt.value = down ? Date.now() : null
    remoteNow.value = Date.now()
    if (down) remoteTick = setInterval(() => { remoteNow.value = Date.now() }, 1000)
  },
  { immediate: true },
)
onBeforeUnmount(() => { if (remoteTick) clearInterval(remoteTick) })

const remoteDownSeconds = computed<number>(() =>
  remoteDownAt.value == null ? 0 : Math.max(0, Math.floor((remoteNow.value - remoteDownAt.value) / 1000))
)

// SSH Remote terminal pane: a banner once its ssh ends, reconnecting on its
// own when ssh lost the link (useSshReconnect).
const sshDown = computed(() => !!props.sshRemote && (displayStatus.value === 'exited' || displayStatus.value === 'error'))
const sshNow = ref(Date.now())
let sshTick: ReturnType<typeof setInterval> | null = null
watch(sshDown, (down) => {
  if (sshTick) clearInterval(sshTick)
  sshNow.value = Date.now()
  sshTick = down ? setInterval(() => { sshNow.value = Date.now() }, 1000) : null
}, { immediate: true })
onBeforeUnmount(() => { if (sshTick) clearInterval(sshTick) })
const ssh = useSshReconnect({
  down: () => sshDown.value,
  exitCode: () => props.sshExitCode,
  reconnect: () => props.sshReconnect?.() ?? Promise.resolve('other'),
})
const sshRetryInSeconds = computed<number | null>(() =>
  ssh.nextAt.value == null ? null : Math.max(0, Math.round((ssh.nextAt.value - sshNow.value) / 1000))
)
const sshLabel = computed(() => (props.sshRemote ? sshTargetLabel(props.sshRemote) : ''))
/** The CLI an SSH pane runs on the host; '' for an SSH terminal. */
const sshCli = computed(() => (props.sshRemote?.cli && props.sshRemote.cli !== SSH_TERMINAL ? props.sshRemote.cli : ''))
const sshCliLabel = computed(() => agentProfileFor(sshCli.value)?.label ?? sshCli.value)

// ── Rich output view ─────────────────────────────────────────────────────────
// Laid over the terminal, never in place of it: .xterm-host keeps its size and
// its scrollback, so switching back shows the terminal exactly as it was.
const richTurns = inject(richTurnsKey, null)
// A CLI without a log Navide reads (or out of its reach: remote, SSH) shows
// Navide's own record of its turns (lib/richScreenRecord.ts).
const richSupported = computed(
  () => !!richTurns && (recordsScreenTurns(props) || RICH_OUTPUT_VENDORS.has(props.agentKey ?? ''))
)
// A pane that took another's place shows the view that one showed.
const richMode = ref(richPaneState.showsFormatted(props.paneId))
/** The person pressed the toggle, so the view may take the keyboard. */
let richByHand = false
watch(richMode, (on) => {
  richByHand = on
  richPaneState.setFormatted(props.paneId, on)
}, { flush: 'sync' })
// The backend keeps a copy with the terminal, for the window this one's CLI goes
// on in: this page reloaded, or a window the pane is moved to.
const RICH_KEEP_MS = 300
let richToKeep: KeptRichInput | null = null
let richKeepTimer: ReturnType<typeof setTimeout> | undefined
function keepRichNow(): void {
  clearTimeout(richKeepTimer)
  richKeepTimer = undefined
  const id = terminal.sessionId.value
  if (!richToKeep || !id) return
  void props.terminalPort.keepRichInput?.(id, richToKeep).catch(() => {}) // sent again once connected
  richToKeep = null
}
function noteRich(): void {
  const draft = richPaneState.forNextWindow(props.paneId)
  richToKeep = { text: draft?.text ?? '', in_cli: draft?.inCli ?? '', formatted: richPaneState.showsFormatted(props.paneId) }
  clearTimeout(richKeepTimer)
  richKeepTimer = setTimeout(keepRichNow, RICH_KEEP_MS)
}
const stopHearingRich = richPaneState.onChange(props.paneId, noteRich)
watch(() => terminal.sessionId.value, (id) => {
  if (!id) return
  const kept = terminal.attachedRichInput?.value
  if (kept) {
    terminal.attachedRichInput.value = null
    richPaneState.setDraft(props.paneId, { text: kept.text, inCli: kept.in_cli })
    richMode.value = kept.formatted
    richByHand = false
  } else if (richMode.value || richPaneState.draft(props.paneId)) noteRich() // a CLI of its own, which holds none of it
}, { immediate: true })
watch(() => props.terminalPort.status.value, (now, was) => {
  if (now === 'connected' && was !== 'connected' && (richMode.value || richPaneState.draft(props.paneId))) noteRich()
})
window.addEventListener('beforeunload', keepRichNow)
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', keepRichNow)
  stopHearingRich()
  keepRichNow()
})
const richTurnList = computed(() => richTurns?.turnsFor(props.paneId) ?? [])
const richTop = ref(0)
let richHeaderObserver: ResizeObserver | null = null
watch(
  () => richMode.value && richSupported.value,
  (on) => {
    richHeaderObserver?.disconnect()
    richHeaderObserver = null
    if (!on) return
    void nextTick(() => {
      const host = containerRef.value
      if (!host) return
      richTop.value = host.offsetTop
      if (typeof ResizeObserver !== 'undefined' && headerRef.value) {
        richHeaderObserver = new ResizeObserver(() => (richTop.value = host.offsetTop))
        richHeaderObserver.observe(headerRef.value)
      }
    })
  },
  { immediate: true }
)
onBeforeUnmount(() => richHeaderObserver?.disconnect())
// Change cards sit over the top of the terminal, right under the header,
// whose height varies with its sub line, so it is measured.
const changeTop = ref(0)
/** Bottom of the pane's name in the header: in a short pane the cards go up over the rest of it. */
const changeNameBottom = ref(0)
function measureChangeRoom(host: HTMLElement): void {
  changeTop.value = host.offsetTop
  const header = headerRef.value
  const name = header?.querySelector('.title, .title-edit')
  changeNameBottom.value = header && name ? Math.ceil(name.getBoundingClientRect().bottom - header.getBoundingClientRect().top) : 0
}
let changeHeaderObserver: ResizeObserver | null = null
watch(
  () => !!props.changeRequests?.length,
  (on) => {
    changeHeaderObserver?.disconnect()
    changeHeaderObserver = null
    if (!on) return
    void nextTick(() => {
      const host = containerRef.value
      if (!host) return
      measureChangeRoom(host)
      if (typeof ResizeObserver !== 'undefined' && headerRef.value) {
        changeHeaderObserver = new ResizeObserver(() => measureChangeRoom(host))
        changeHeaderObserver.observe(headerRef.value)
      }
    })
  },
  { immediate: true }
)
onBeforeUnmount(() => changeHeaderObserver?.disconnect())
// The header's subtitle leaves out "ready" while Formatted shows (App paneSubtitle).
watch(
  () => richMode.value && richSupported.value,
  (on) => (on ? richViewPanes.add(props.paneId) : richViewPanes.delete(props.paneId)),
  { immediate: true }
)
onBeforeUnmount(() => richViewPanes.delete(props.paneId))
// Switching views keeps the reader on the same turn: Formatted opens at the
// turn the terminal shows, and the terminal scrolls to the turn Formatted
// showed. Pre-flush, so the view is still mounted when it is switched off.
const richViewRef = ref<{ topTurnId(): number | null; reload(): void } | null>(null)
const richAnchorTurnId = ref<number | null>(null)
function richTurnRows(): (number | null)[] {
  return locateTurnRows(terminal.readBufferLines(), richTurnList.value.map((t) => t.prompt))
}
watch(
  () => richMode.value && richSupported.value,
  (on, was) => {
    const turns = richTurnList.value
    if (on) {
      const view = terminal.viewport()
      const rows = view.atBottom ? [] : richTurnRows()
      // Above every turn found: the earliest one is the nearest.
      const at = rows.length ? Math.max(turnIndexAtRow(rows, view.top), rows.findIndex((r) => r !== null)) : -1
      richAnchorTurnId.value = at >= 0 ? turns[at].id : null
    } else if (was) {
      const id = richViewRef.value?.topTurnId() ?? null
      if (id === null) return terminal.scrollToBottom()
      const row = rowForTurnIndex(richTurnRows(), turns.findIndex((t) => t.id === id))
      if (row !== null) terminal.scrollToRow(row)
    }
  },
  { flush: 'pre' }
)
// The Formatted view's way in: this terminal's own input paths, nothing new.
provide(paneInputKey, {
  paneId: props.paneId,
  agentKey: computed(() => props.agentKey ?? ''),
  displayStatus: computed(() => String(displayStatus.value ?? '')),
  awaitingKind: terminal.awaitingKind,
  typeKeys: (data) => terminal.typeKeys(data),
  answerKeys: (data) => terminal.answerKeys(data),
  typeNewline: () => terminal.typeNewline(),
  insertText: (text, opts) => terminal.insertText(text, opts),
  pastesLinesAsOne: () => terminal.isBracketedPasteActive() || agentUsesBracketedPaste(props.agentKey),
  interrupt: () => terminal.interrupt(),
  stop: () => props.stopPane?.(),
  takesKeyboard: () => richByHand || (!!props.isFocus && (!document.activeElement || document.activeElement === document.body)),
  draftText: () => terminal.draftText(),
  readScreenTail: (maxLines) => terminal.readScreenTail(maxLines),
  readVisibleScreen: () => terminal.readVisibleScreen(),
  readVisibleLines: () => terminal.readVisibleLines(),
  readStyledScreen: () => terminal.readStyledScreenRows(),
  onScreenChange: (listener) => terminal.onScreenChange(listener),
  cursorKeysApplication: () => terminal.cursorKeysApplication(),
  clickCell: (row: number, col: number) => terminal.clickCell(row, col),
  cursorCell: () => terminal.cursorCell(),
  onScreen: () => props.onScreen ?? true,
  fontSize: terminalFontSize,
  saveClipboardImage: async (image) => (await props.terminalPort.saveClipboardImage?.(image)) ?? null,
  drop: (e) => onTerminalDrop(e),
  contextMenu: (selection) => props.terminalPort.showContextMenu?.(selection),
  openPath: (raw) => terminal.openPathLink(raw),
  focusTerminal: () => terminal.focus(),
  relaunchInterrupted: computed(() => props.relaunchInterrupted ?? null),
  continueAvailable: showContinueButton,
  continueResume: () => emit('continue-resume'),
  canSwitchCli: computed(() => !!props.switchCli),
  cliLabel,
  switchCli: () => props.switchCli?.(),
})

// ── Agent pane ───────────────────────────────────────────────────────────────
const agentConsole = inject(agentConsoleKey, null)
/** The agent prop when given, else what the app's agent console knows of
 *  this pane; undefined for a CLI pane. */
const agentView = computed<AgentPaneInfo | undefined>(
  () => props.agent ?? agentConsole?.paneInfo(props.paneId, props.agentKey, props.title)
)

// ── Role picker ──────────────────────────────────────────────────────────────
// Sets or changes the role of an open CLI pane. Never offered on a shell pane:
// the role prompt would be typed in as a command line.
const rolePickerShown = computed(
  () => !!props.setRole && !!props.agentKey && props.agentKey !== 'terminal' && !agentView.value
)
const roleLabel = computed(() => {
  const role = props.roles?.find((r) => r.key === props.roleKey)
  return role ? roleDisplayLabel(role, (k) => i18n.global.t(k)) : props.roleKey
})

// Opened from the header's "⋯": the menu drops from that button, its right
// edge on the button's, where the "⋯" menu itself was.
const roleMenuPos = ref<{ right: number; top: number } | null>(null)
function onRoleMenuOutside(): void { closeRoleMenu() }
function onRoleMenuKey(e: KeyboardEvent): void { if (e.key === 'Escape') closeRoleMenu() }
function closeRoleMenu(): void {
  roleMenuPos.value = null
  document.removeEventListener('mousedown', onRoleMenuOutside)
  document.removeEventListener('keydown', onRoleMenuKey)
}
function toggleRoleMenu(): void {
  if (roleMenuPos.value) { closeRoleMenu(); return }
  const r = moreBtnRef.value?.getBoundingClientRect()
  roleMenuPos.value = { right: Math.max(4, window.innerWidth - (r?.right ?? 0)), top: (r?.bottom ?? 0) + 4 }
  document.addEventListener('mousedown', onRoleMenuOutside)
  document.addEventListener('keydown', onRoleMenuKey)
  // Reached from a menu item, so a keyboard user lands on the current role.
  void nextTick(() => document.querySelector<HTMLElement>(`#${roleMenuId} [aria-checked="true"]`)?.focus())
}
function pickRole(key: string): void {
  closeRoleMenu()
  if (key !== (props.roleKey ?? '')) props.setRole?.(key)
}
onBeforeUnmount(closeRoleMenu)
/** Panes narrower than this start with the control panel folded (decision 1). */
const AGENT_PANEL_FOLD_BELOW_PX = 720
const agentPanelCollapsed = ref(false)
const headerRef = ref<HTMLElement | null>(null)
/** The panel sits under the header, beside the terminal; the header's height
 *  varies with its sub line, so it is measured rather than assumed. */
const agentPanelTop = ref(0)
let headerObserver: ResizeObserver | null = null
const agentNow = ref(Date.now())
let agentTick: ReturnType<typeof setInterval> | null = null

function toggleAgentPanel(): void {
  agentPanelCollapsed.value = !agentPanelCollapsed.value
}

/** Below the fold width the header ranks its badges status > channel >
 *  schedule > other, and folds the others behind "…" (CLI panes unchanged). */
const agentNarrow = ref(false)
const agentBadgesOpen = ref(false)
/** How many "other" badges the narrow header is folding right now. */
const agentFoldedBadges = ref(0)
const AGENT_OTHER_BADGES = '.commander-inline, .muted-inline, .readback-toggle, .stale-config-inline, .cli-risk-inline, .pane-guard'
let paneObserver: ResizeObserver | null = null
let badgeObserver: MutationObserver | null = null

function countAgentBadges(): void {
  agentFoldedBadges.value = headerRef.value?.querySelectorAll(AGENT_OTHER_BADGES).length ?? 0
}

watch(
  () => !!agentView.value,
  (isAgent) => {
    headerObserver?.disconnect()
    headerObserver = null
    paneObserver?.disconnect()
    paneObserver = null
    badgeObserver?.disconnect()
    badgeObserver = null
    if (agentTick !== null) clearInterval(agentTick)
    agentTick = null
    if (!isAgent) return
    void nextTick(() => {
      const root = containerRef.value?.parentElement
      const width = root?.clientWidth ?? 0
      if (width > 0 && width < AGENT_PANEL_FOLD_BELOW_PX) agentPanelCollapsed.value = true
      agentNarrow.value = width > 0 && width < AGENT_PANEL_FOLD_BELOW_PX
      if (root && typeof ResizeObserver !== 'undefined') {
        paneObserver = new ResizeObserver(() => {
          const w = root.clientWidth
          agentNarrow.value = w > 0 && w < AGENT_PANEL_FOLD_BELOW_PX
        })
        paneObserver.observe(root)
      }
      const header = headerRef.value
      if (!header) return
      countAgentBadges()
      if (typeof MutationObserver !== 'undefined') {
        badgeObserver = new MutationObserver(countAgentBadges)
        badgeObserver.observe(header, { childList: true, subtree: true })
      }
      agentPanelTop.value = header.offsetHeight
      if (typeof ResizeObserver !== 'undefined') {
        headerObserver = new ResizeObserver(() => (agentPanelTop.value = header.offsetHeight))
        headerObserver.observe(header)
      }
    })
    agentTick = setInterval(() => (agentNow.value = Date.now()), 30_000)
  },
  { immediate: true }
)
onBeforeUnmount(() => {
  headerObserver?.disconnect()
  paneObserver?.disconnect()
  badgeObserver?.disconnect()
  if (agentTick !== null) clearInterval(agentTick)
})

// ── CLI header "⋯" ──────────────────────────────────────────────────────────
/** Every CLI pane has a "⋯" holding role, ask several and notification mute.
 *  A CLI pane narrower than this also moves the Formatted view's reload
 *  there; nothing else folds: the header row wraps instead. Measured on the
 *  pane itself, as the agent panel fold is. */
const HEADER_FOLD_BELOW_PX = 560
const paneNarrow = ref(false)
let foldObserver: ResizeObserver | null = null
onMounted(() => {
  const root = containerRef.value?.parentElement
  if (!root) return
  const measure = (): void => {
    const w = root.clientWidth
    paneNarrow.value = w > 0 && w < HEADER_FOLD_BELOW_PX
  }
  measure()
  if (typeof ResizeObserver !== 'undefined') {
    foldObserver = new ResizeObserver(measure)
    foldObserver.observe(root)
  }
})
onBeforeUnmount(() => foldObserver?.disconnect())
const headerFolded = computed(() => paneNarrow.value && !agentView.value)

// One of these marks at a time, the first that holds: the conversation (picked or
// to be picked), a CLI that never printed, then the account not switched yet.
const conversationMark = computed(() => !!props.conversation?.badge && !agentView.value)
const needsYouMark = computed(() => !!terminal.silentStart?.value && !conversationMark.value)

const moreBtnRef = ref<HTMLElement | null>(null)
const moreMenuRef = ref<HTMLElement | null>(null)
const moreMenuPos = ref<{ right: number; top: number } | null>(null)
const moreMenuId = `pane-more-menu-${props.paneId}`
const roleMenuId = `pane-role-menu-${props.paneId}`
function moreMenuItems(): HTMLElement[] {
  return [...(moreMenuRef.value?.querySelectorAll<HTMLElement>('[role^="menuitem"]:not([disabled])') ?? [])]
}
function onMoreMenuOutside(e: MouseEvent): void {
  const t = e.target as Node | null
  if (t && (moreMenuRef.value?.contains(t) || moreBtnRef.value?.contains(t))) return
  closeMoreMenu()
}
function closeMoreMenu(refocus = false): void {
  if (!moreMenuPos.value) return
  moreMenuPos.value = null
  document.removeEventListener('mousedown', onMoreMenuOutside, true)
  if (refocus) moreBtnRef.value?.focus()
}
function toggleMoreMenu(): void {
  if (moreMenuPos.value) { closeMoreMenu(); return }
  const r = moreBtnRef.value?.getBoundingClientRect()
  moreMenuPos.value = { right: Math.max(4, window.innerWidth - (r?.right ?? 0)), top: (r?.bottom ?? 0) + 4 }
  document.addEventListener('mousedown', onMoreMenuOutside, true)
  void nextTick(() => moreMenuItems()[0]?.focus())
}
function onMoreMenuKey(e: KeyboardEvent): void {
  if (e.key === 'Escape') { e.preventDefault(); closeMoreMenu(true); return }
  if (e.key === 'Tab') { closeMoreMenu(); return }
  const items = moreMenuItems()
  if (!items.length) return
  const at = items.indexOf(document.activeElement as HTMLElement)
  const next = e.key === 'ArrowDown' ? (at + 1) % items.length
    : e.key === 'ArrowUp' ? (at - 1 + items.length) % items.length
      : e.key === 'Home' ? 0
        : e.key === 'End' ? items.length - 1
          : -1
  if (next < 0) return
  e.preventDefault()
  items[next].focus()
}
/** Runs one menu item: the same call as the button it stands in for. */
function fromMoreMenu(action: () => void): void {
  closeMoreMenu()
  action()
}
onBeforeUnmount(() => closeMoreMenu())

/** The hint row under a CLI pane's first row shows only when one of its
 *  chips does; each condition is the one its chip renders under. */
const guard = inject(guardKey, null)
const hasHints = computed(() => {
  const ended = displayStatus.value === 'exited' || displayStatus.value === 'error'
  return !!props.routing
    || !!commanderBody.value
    || !!commanderMark.value
    || !!props.isCommander
    || !!props.queuedMessages
    || !!props.muted
    || !!props.loginExpired
    || !!switchInterrupted.value
    || !!accountCopied.value
    || !!props.conversation?.badge
    || !!props.mcpNeverConnected
    || (props.exitCode != null && ended)
    || (props.stuckSince != null && !ended)
    || !!terminal.silentStart?.value
    || (!!props.staleConfig?.length && !ended)
    || !!props.updateAvailable
    || !!props.usageLimitHit
    || (!!cliRisk && !!cliRiskState.value?.signals.length && !props.restoring && props.onScreen !== false)
    || (!!guard?.available.value && !!guard.taintFor(props.paneId))
})

/** The enabled schedule that wakes this agent next, for the header chip. */
const agentNextRun = computed(() => {
  if (!agentView.value) return null
  const job = agentConsole?.nextJob(props.paneId, props.title)
  const at = job?.state?.next_run_at
  return job && typeof at === 'number' ? { name: job.name, time: formatClock(at) } : null
})

/** "Hermes Agent · resident since 11/7" under the identity name. */
const agentVendorLine = computed(() => {
  const a = agentView.value
  if (!a) return ''
  if (a.createdAt <= 0) return a.vendor
  const at = new Date(a.createdAt)
  const now = new Date(agentNow.value)
  if (at.toDateString() === now.toDateString()) return i18n.global.t('agentPane.header.vendor-today', { vendor: a.vendor })
  return i18n.global.t('agentPane.header.vendor-since', { vendor: a.vendor, date: at.toLocaleDateString([], { month: 'numeric', day: 'numeric' }) })
})

/** Model · this turn N min · last done HH:MM — replaces the CLI sub line. */
const agentSubLine = computed(() => {
  const a = agentView.value
  if (!a) return ''
  const t = i18n.global.t
  const parts = [a.model ? t('agentPane.header.model', { model: a.model }) : t('agentPane.header.model-default')]
  const clock = agentConsole?.turnFor(props.paneId)
  if (clock?.startedAt != null && displayStatus.value === 'running') {
    parts.push(t('agentPane.header.turn', { minutes: Math.max(0, Math.round((agentNow.value - clock.startedAt) / 60_000)) }))
  }
  parts.push(clock?.endedAt != null
    ? t('agentPane.header.last-done', { time: formatLoopTime(clock.endedAt) })
    : t('agentPane.header.never-done'))
  return parts.join(' · ')
})

/** Duty · memory · bindings · dispatched panes, for the body's identity row. */
const commanderIdentityLine = computed(() => {
  const c = commanderBody.value
  if (!c) return ''
  const t = i18n.global.t
  const parts: string[] = []
  const duty = c.duty.split('\n').find((l) => l.trim())?.trim()
  if (duty) parts.push(duty)
  parts.push(t('commander.identity.memory', { count: c.memory_lines ?? 0 }))
  const chats = c.bindings.filter((b) => b.kind === 'channel_binding').length
  const jobs = c.bindings.filter((b) => b.kind === 'scheduler_job').length
  if (chats) parts.push(t('commander.identity.chats', { count: chats }))
  if (jobs) parts.push(t('commander.identity.schedules', { count: jobs }))
  // The tree, like the sidebar and the dispatch tree: dispatch_counts is only
  // as fresh as the last summary, and a new dispatch sends none.
  const dispatched = dispatchedNodes(commanders.trees.value[c.id]).filter((n) => !n.closed_at).length
  parts.push(t('commander.identity.dispatched', { count: dispatched }))
  return parts.join(' · ')
})

/** The failed-start card's Restart, through App's own rebuild so the pane's startup steps run again: onto its conversation when it has one to resume,
 *  otherwise a clean start (the same path a remote pane's Reconnect takes). */
function restartFailedSpawn(): void {
  emit('restart', !!props.rebuildVisible && !!props.canRebuild, false)
}
/** The same for a folder the user had refused. */
function restartRefused(): void {
  emit('restart', !!props.rebuildVisible && !!props.canRebuild, true)
}

defineExpose({
  toggleAgentPanel,
  runsOnAccount,
  spawn: terminal.spawn,
  spawnRetry: terminal.spawnRetry,
  spawnGaveUp: terminal.spawnGaveUp,
  silentStart: terminal.silentStart,
  startHeld: terminal.startHeld,
  startHeldNow: terminal.startHeldNow,
  declineHeldStart: terminal.declineHeldStart,
  retrySpawn: terminal.retrySpawn,
  createParkedNow: terminal.createParkedNow,
  interrupt: terminal.interrupt,
  kill: terminal.kill,
  focus: terminal.focus,
  status: terminal.status,
  displayStatus,
  liveStatus: terminal.liveStatus,
  stoppedBy: terminal.stoppedBy,
  stopIneffective: terminal.stopIneffective,
  noteInterruptEvidence: terminal.noteInterruptEvidence,
  stopHeldForUser: terminal.stopHeldForUser,
  markAgentTurnStart: terminal.markAgentTurnStart,
  liftAgentStop: terminal.liftAgentStop,
  awaitingKind: terminal.awaitingKind,
  startingStartedAt: terminal.startingStartedAt,
  startingAgeMs: terminal.startingAgeMs,
  cancelPendingCreate: terminal.cancelPendingCreate,
  sessionId: terminal.sessionId,
  // Empty unless this pane reattached to a live PTY, in which case it names
  // the transcript that PTY is really writing to.
  attachedOutputLogFile: terminal.attachedOutputLogFile,
  attachedBypassDropped: terminal.attachedBypassDropped,
  attachedProfileId: terminal.attachedProfileId,
  // True once this pane took back a PTY that outlived a window reload.
  reattached: terminal.reattached,
  reattachedAt: terminal.reattachedAt,
  screenKnownAt: terminal.screenKnownAt,
  awaitsRedraw: terminal.awaitsRedraw,
  endedByTwin: terminal.endedByTwin,
  endedWithTwin: terminal.endedWithTwin,
  letGo: terminal.letGo,
  error: terminal.error,
  lastCommand: terminal.lastCommand,
  cleanBuffer: terminal.cleanBuffer,
  cleanBytesSeen: terminal.cleanBytesSeen,
  resumeSpawnedAt: terminal.resumeSpawnedAt,
  navideDirs: terminal.navideDirs,
  lastActivityAt: terminal.lastActivityAt,
  lastRawActivityAt: terminal.lastRawActivityAt,
  // The person at the keyboard, for App.vue's messaging idle gate.
  hasDraft: terminal.hasDraft,
  draftText: terminal.draftText,
  noteLineSubmitted: terminal.noteLineSubmitted,
  inputKnownEmpty: terminal.inputKnownEmpty,
  unsentPrompt: terminal.unsentPrompt,
  // The prompt last sent with Enter, for Restore (lib/claudeComposer.ts).
  lastSubmittedPrompt: terminal.lastSubmittedPrompt,
  lastSubmittedAt: terminal.lastSubmittedAt,
  lastUserKeyAt: terminal.lastUserKeyAt,
  // What the CLI on the other end actually asked for, for injectText's guards.
  isBracketedPasteActive: terminal.isBracketedPasteActive,
  terminalSize: terminal.terminalSize,
  // The ⌘V path (never submits), false when the text would be dropped; voice
  // dictation types its text through it.
  insertText: terminal.insertText,
  markTurnComplete: terminal.markTurnComplete,
  turnEndOutputStats: terminal.turnEndOutputStats,
  markNeedsInput: terminal.markNeedsInput,
  clearNeedsInput: terminal.clearNeedsInput,
  markBoxOnScreen: terminal.markBoxOnScreen,
  holdNeedsInput: terminal.holdNeedsInput,
  releaseNeedsInputHold: terminal.releaseNeedsInputHold,
  awaitingHeld: terminal.awaitingHeld,
  noteAnswerKeys: terminal.noteAnswerKeys,
  lastAnswerKeysAt: terminal.lastAnswerKeysAt,
  permissionWaitLive: terminal.permissionWaitLive,
  markTurnInterrupted: terminal.markTurnInterrupted,
  markQuestion: terminal.markQuestion,
  clearQuestion: terminal.clearQuestion,
  markDeliveredPending: terminal.markDeliveredPending,
  clearDeliveredPending: terminal.clearDeliveredPending,
  noteBackgroundTasks: terminal.noteBackgroundTasks,
  hasLiveBackgroundTasks: terminal.hasLiveBackgroundTasks,
  hasTrackedBackgroundTasks: terminal.hasTrackedBackgroundTasks,
  trackedBackgroundTaskIds: terminal.trackedBackgroundTaskIds,
  markBufferPosition: terminal.markBufferPosition,
  recleanBuffer: terminal.recleanBuffer,
  flushPendingClean: terminal.flushPendingClean,
  readRenderedText: terminal.readRenderedText,
  readScreenTail: terminal.readScreenTail,
  readVisibleScreen: terminal.readVisibleScreen,
  // The screen with its colours: which choice opencode/kilo highlights (chat answers).
  readStyledScreenRows: terminal.readStyledScreenRows,
  // The pane's scrollback for a replacement pane to replay (quota-failover restart).
  serializeScrollback: terminal.serializeScrollback,
  readLineBeforeCursor: terminal.readLineBeforeCursor,
  fitTerminal: terminal.fitTerminal,
  lockCols: terminal.lockCols,
  isColsCapped: terminal.isColsCapped,
  unlockCols: terminal.unlockCols,
  redraw: terminal.redraw,
  // STOP badge: App.vue owns persistence; it reflects stored/broadcast truth
  // into this pane's composable ref via setStopped (no persist side-effect).
  // Cleared elsewhere means a person resumed it there: drop the gate hold too.
  setStopped: (v: boolean) => {
    terminal.isStopped.value = v
    if (!v) terminal.stopHeldForUser.value = false
  }
})

/** True when the drag carries a CLI pane's identity (pane→pane context share)
 *  rather than files/text (path insert). Readable during dragover: the TYPES
 *  are visible in protected mode even though the data is not. */
function isCliPaneDrag(e: DragEvent): boolean {
  const types = e.dataTransfer?.types
  return !!types && (types.includes(CLI_CONTEXT_MIME) || types.includes(PANE_ID_MIME))
}

function onTerminalDragOver(e: DragEvent): void {
  e.preventDefault()
  if (isPlanDrag(e.dataTransfer?.types)) {
    isPlanDragOver.value = true
    isCliDragOver.value = false
    isDragOver.value = false
    return
  }
  const cli = isCliPaneDrag(e)
  // Dragging this pane's own header over its own terminal is a no-op — don't
  // advertise a drop target for it.
  isCliDragOver.value = cli && !draggingSelf
  isDragOver.value = !cli
}

function onTerminalDragLeave(): void {
  isDragOver.value = false
  isCliDragOver.value = false
  isPlanDragOver.value = false
}

// Modifier that forces text selection while a CLI has mouse reporting on.
// xterm binds it to Option on macOS (macOptionClickForcesSelection) and to
// Shift everywhere else.
const selectModifierLabel = isMacPlatform() ? '⌥ Option' : 'Shift'

// xterm's selection lives outside the DOM, so main cannot read it from the
// context-menu params — pass it along with the request.
function onTerminalContextMenu(e: MouseEvent): void {
  // Off macOS, a CLI with mouse reporting on already received this click —
  // Claude Code pastes or copies on it — so a menu would offer a second
  // Paste. Shift keeps the click from the CLI and still opens the menu.
  if (!isMacPlatform() && !e.shiftKey && terminal.isMouseTracking()) return
  props.terminalPort.showContextMenu?.(terminal.getSelection())
}

async function onTerminalDrop(e: DragEvent): Promise<void> {
  isDragOver.value = false
  isCliDragOver.value = false
  isPlanDragOver.value = false
  if (terminal.displayStatus.value === 'exited' || terminal.displayStatus.value === 'error') return
  // Plan document dropped onto this terminal: App.vue owns pane state, so it
  // pastes the plan's path into this pane's input.
  if (isPlanDrag(e.dataTransfer?.types)) {
    const ref = parsePlanRefPayload(e.dataTransfer?.getData(PLAN_REF_MIME) || '')
    if (ref) emit('plan-drop', ref)
    return
  }
  // CLI pane dropped onto this terminal: share its recent output with this pane.
  // App.vue owns pane state, so it resolves the buffer and does the paste.
  if (isCliPaneDrag(e)) {
    const sourcePaneIds = resolveCliDropSources(
      e.dataTransfer?.getData(CLI_CONTEXT_MIME) || '',
      e.dataTransfer?.getData(PANE_ID_MIME) || '',
      e.dataTransfer?.getData(PANE_BATCH_MIME) || '',
      props.paneId
    )
    if (sourcePaneIds.length) emit('cli-context-drop', sourcePaneIds)
    return
  }
  const dropped = extractDropPaths(e)
  if (!dropped.length) return
  const paths = await stabilizeDroppedPaths(dropped)
  terminal.pasteFromClipboard(paths.map(escapeDraggedPath).join(' '))
}

// Drag the pane (by its header) onto a tab to move it into that run group,
// or onto another pane's header to reorder (see the drop handlers below).
/** Pane ids this header drag carries — the whole multi-selection when this pane
 *  belongs to one, otherwise just this pane. */
function headerDragBatch(): string[] {
  const batch = props.selectionBatchIds ?? []
  return batch.includes(props.paneId) ? batch : [props.paneId]
}

function onHeaderDragStart(e: DragEvent): void {
  if (!e.dataTransfer) return
  const batch = headerDragBatch()
  // Carry a fast local snapshot; AI Chat still fetches authoritative live
  // metadata and rendered output on drop through the pane-buffer IPC relay.
  writeCliPaneDragPayload(e.dataTransfer, {
    paneId: props.paneId,
    agentKey: props.agentKey ?? '',
    label: props.title,
    sessionId: props.cliSessionId || null,
    sessionHomeId: props.sessionHomeId ?? '',
    workspacePath: props.workspacePath ?? '',
    conversationLogPath: props.conversationLogPath ?? ''
  }, batch)
  setBatchDragImage(
    e.dataTransfer,
    batch.length,
    i18n.global.t('action.dragging-panes', { count: batch.length })
  )
  e.dataTransfer.effectAllowed = 'move'
  draggingSelf = true
}

/** True when a batch drag is in flight and this pane belongs to THIS window's
 *  multi-selection — the pane is being dragged, so it is not a reorder target
 *  for its own batch. The payload is unreadable during dragover, so the test is
 *  the batch TYPE plus the local selection. That over-matches for a batch
 *  dragged in from another window (this window may have its own selection), and
 *  the effect is only that no drop highlight appears: a cross-window header drop
 *  reorders nothing either way, since the dragged ids are not panes of this
 *  window. */
function isOwnBatchMember(e: DragEvent): boolean {
  return !!e.dataTransfer?.types.includes(PANE_BATCH_MIME)
    && (props.selectionBatchIds ?? []).includes(props.paneId)
}

// Drop target for pane reordering: another pane's header dropped onto this
// header emits 'reorder-drop' with the dragged pane's id; App.vue moves that
// pane into this pane's slot. During dragover the payload is unreadable
// (dataTransfer protected mode), so hovering is gated on the data TYPE plus a
// local "this pane is the drag source" flag — the id check happens on drop.
const isReorderDragOver = ref(false)
let draggingSelf = false

function onHeaderDragEnd(e: DragEvent): void {
  draggingSelf = false
  isReorderDragOver.value = false
  // Cross-window handoff. Chromium DOES deliver same-app cross-window drops
  // to another window's drop targets (verified 2026-07-24) — a consumed drop,
  // local or cross-window, reports dropEffect 'move' here and needs no
  // follow-up. A release over a NON-accepting area consumes nothing, so
  // dropEffect stays 'none' — only then ask main to route the pane to the
  // window under the pointer. (Esc-cancel also reports 'none' —
  // indistinguishable in Chromium, which suppresses keyboard events during a
  // drag; main drops the release when it lands inside this window's own
  // bounds, which covers the common cancel-in-place case.)
  if (e.dataTransfer?.dropEffect !== 'none') return
  props.terminalPort.reportDragEnd?.(props.paneId, e.screenX, e.screenY, headerDragBatch())
}

function onHeaderDragOver(e: DragEvent): void {
  if (draggingSelf || isOwnBatchMember(e) || !e.dataTransfer?.types.includes('application/x-pane-id')) return
  e.preventDefault()
  isReorderDragOver.value = true
}

function onHeaderDragLeave(): void {
  isReorderDragOver.value = false
}

function onHeaderDrop(e: DragEvent): void {
  isReorderDragOver.value = false
  const draggedId = e.dataTransfer?.getData('application/x-pane-id') || ''
  if (!draggedId || draggedId === props.paneId) return
  emit('reorder-drop', draggedId)
}

const { skills: promptSkills } = usePromptSkills()
/** The skill picker is showing (or about to). The header's own native tooltip
 *  would otherwise be drawn on top of the ring. */
const skillMenuActive = ref(false)
/** While the loop runs the default skill is left out: casting it would toggle
 *  the loop off, and the badge is already the off-switch. */
const castableSkills = computed(() =>
  castablePromptSkills(promptSkills.value).filter((s) => !(props.loopActive && s.isDefault))
)

/** Single source for the loop badge's 3-way state machine (waiting /
 *  estimate / plain): which i18n keys to render and the formatted time they
 *  interpolate — the template's text and tooltip both read from here. */
const loopBadge = computed(() => {
  if (props.loopWaitUntil != null) {
    return {
      textKey: 'pane.terminal.loop-badge-resume' as string | null,
      titleKey: 'pane.terminal.loop-waiting-tooltip',
      time: formatLoopTime(props.loopWaitUntil)
    }
  }
  if (props.loopEstimateResetAt != null) {
    return {
      textKey: 'pane.terminal.loop-badge-estimate' as string | null,
      titleKey: props.loopEstimateWeekly
        ? 'pane.terminal.loop-estimate-weekly-tooltip'
        : 'pane.terminal.loop-estimate-tooltip',
      time: formatLoopTime(props.loopEstimateResetAt)
    }
  }
  return { textKey: null as string | null, titleKey: 'pane.terminal.loop-badge-tooltip', time: '' }
})

/** The badge is the off-switch while the loop runs; while waiting it is a
 *  click-to-resume-now affordance. */
function onLoopBadgeClick(e: MouseEvent): void {
  e.stopPropagation()
  if (props.loopWaitUntil != null) emit('loop-resume-now')
  else emit('toggle-loop')
}

/** The quota badge can be wrong (or already moot) — let the user drop it. */
// window.confirm froze the whole window, a chat's key presses included (T26).
async function onUsageLimitBadgeClick(): Promise<void> {
  if (!(await notifyConfirm(i18n.global.t('pane.terminal.usage-limit-dismiss-confirm')))) return
  emit('usage-limit-dismiss')
}

onMounted(() => {
  if (containerRef.value) terminal.mount(containerRef.value)
})
</script>

<template>
  <div
    :class="['pane', { 'pane-focus': isFocus, 'pane-selected': isSelected, 'pane-agent': agentView, 'pane-agent-awaiting': agentView && displayStatus === 'awaiting', 'pane-agent-narrow': agentView && agentNarrow, 'agent-badges-open': agentView && agentNarrow && agentBadgesOpen, 'pane-folded': headerFolded }]"
    :style="agentView ? { '--agent-color': agentView.color } : undefined"
  >
    <button
      v-if="agentView && rebuildVisible"
      class="rebuild-btn"
      :disabled="rebuilding || !canRebuild"
      @click.stop="emit('rebuild')"
      v-icon-tip="{
        label: $t('iconTip.rebuild'),
        command: 'workbench.action.rebuildFocusedPane',
        desc: canRebuild ? $t('iconTip.rebuild-desc') : $t('pane.terminal.rebuild-tooltip-disabled'),
      }"
      :aria-label="canRebuild ? $t('pane.terminal.rebuild-tooltip') : $t('pane.terminal.rebuild-tooltip-disabled')"
    ><RebuildIcon /></button>
    <button v-if="agentView" class="minimize-btn" @click.stop="emit('minimize')" v-icon-tip="$t('pane.terminal.minimize-tooltip')">⊟</button>
    <header
      ref="headerRef"
      :class="['pane-header', { 'drag-over': isReorderDragOver }]"
      data-tour="pane-header"
      :draggable="!editingTitle"
      :title="skillMenuActive ? '' : $t('pane.terminal.drag-to-tab-tooltip')"
      @click="emit('set-focus', $event)"
      @dragstart="onHeaderDragStart"
      @dragend="onHeaderDragEnd"
      @dragover="onHeaderDragOver"
      @dragenter="onHeaderDragOver"
      @dragleave="onHeaderDragLeave"
      @drop.prevent="onHeaderDrop"
      @contextmenu.prevent="emit('context-menu', $event)"
    >
      <div class="header-main">
        <span v-if="pipeTag" class="pipe-tag">{{ pipeTag }}</span>
        <span v-if="agentView" class="agent-avatar" aria-hidden="true" data-testid="agent-avatar">{{ agentView.initial }}</span>
        <input
          v-if="editingTitle"
          ref="titleInput"
          class="title-edit"
          v-model="titleDraft"
          @keydown="onTitleKeydown"
          @blur="commitTitleEdit"
          @click.stop
          @dblclick.stop
        />
        <span
          v-else
          v-truncate
          class="title"
          :title="$t('pane.terminal.rename-title-tooltip')"
          @dblclick.stop="startTitleEdit"
        >{{ title }}</span>
        <PaneFavoriteHeart
          v-if="toggleFavorite && !editingTitle"
          :on="!!favorite"
          @toggle="toggleFavorite()"
        />
        <span
          v-if="autoNamed && !editingTitle"
          class="auto-name-mark"
          :title="$t('pane.terminal.auto-named-tooltip')"
        >◦</span>
        <Teleport to="body">
          <div
            v-if="roleMenuPos"
            :id="roleMenuId"
            class="role-menu"
            role="menu"
            data-testid="role-menu"
            :style="{ right: `${roleMenuPos.right}px`, top: `${roleMenuPos.top}px` }"
            @mousedown.stop
          >
            <button
              v-for="opt in [{ key: '', label: $t('label.no-role') }, ...(roles ?? []).map((r) => ({ key: r.key, label: roleDisplayLabel(r, $t) }))]"
              :key="opt.key || '__none'"
              type="button"
              class="role-menu-item"
              :class="{ current: opt.key === (roleKey ?? '') }"
              role="menuitemradio"
              :aria-checked="opt.key === (roleKey ?? '') ? 'true' : 'false'"
              :data-role-key="opt.key"
              @click.stop="pickRole(opt.key)"
            >{{ opt.label }}</button>
          </div>
        </Teleport>
        <span
          v-if="remote && !agentView"
          class="remote-badge"
          role="button"
          data-testid="remote-badge"
          :title="$t('remoteDevcontainer.login-help')"
          @click.stop="openLoginCard(true)"
        >{{ $t('remoteDevcontainer.badge', { host: remote.host, container: remote.container }) }}</span>
        <div v-if="agentView || hasHints" class="header-hints" data-testid="pane-header-hints">
        <RoutingChip v-if="routing" :routing="routing" />
        <span
          v-if="commanderBody && !commanderMark"
          v-truncate
          class="commander-chip commander-body-chip"
          role="button"
          data-testid="commander-body-chip"
          :title="$t('commander.chip.body-tooltip', { name: commanderBody.name })"
          @click.stop="commanders.openDrawer(commanderBody.id)"
          @dblclick.stop
        >{{ commanderBody.icon || '◎' }} {{ $t('commander.chip.body') }}</span>
        <template v-if="commanderMark">
          <span
            v-truncate
            class="commander-chip"
            role="button"
            data-testid="commander-chip"
            :title="$t('commander.chip.dispatched-by', { name: commanderMark.commanderName })"
            @click.stop="openDispatchCard"
            @dblclick.stop
          >{{ commanderMark.icon || '◎' }} {{ commanderMark.commanderName }}</span>
          <span
            v-truncate
            class="cmd-state-chip commander-state-chip"
            :class="commanderStateClass(commanderMark.state)"
            role="button"
            data-testid="commander-state-chip"
            :title="$t('commander.chip.state', { state: $t(`commander.state.${commanderMark.state}`) })"
            @click.stop="commanders.openDetail(commanderMark.commanderId)"
            @dblclick.stop
          >{{ $t(`commander.state.${commanderMark.state}`) }}</span>
        </template>
        <span v-if="agentView" class="agent-vendor" data-testid="agent-vendor" v-truncate>{{ agentVendorLine }}</span>
        <span
          v-if="remote && agentView"
          class="remote-badge"
          role="button"
          data-testid="remote-badge"
          :title="$t('remoteDevcontainer.login-help')"
          @click.stop="openLoginCard(true)"
        >{{ $t('remoteDevcontainer.badge', { host: remote.host, container: remote.container }) }}</span>
        <span v-if="isCommander" class="commander-inline" :title="$t('pane.terminal.commander-tooltip')">{{ $t('label.manager-badge') }}</span>
        <span
          v-if="queuedMessages"
          v-truncate
          class="queued-inline"
          data-testid="queued-messages"
          :data-n="queuedMessages"
          :title="$t('pane.terminal.queued-messages-title')"
        >{{ $t('pane.terminal.queued-messages', { n: queuedMessages }) }}</span>
        <span
          v-if="muted"
          class="muted-inline"
          role="button"
          :title="$t('pane.terminal.muted-tooltip')"
          @click.stop="emit('toggle-mute')"
        ><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8.7 3A6 6 0 0 1 18 8a21.3 21.3 0 0 0 .6 5"></path><path d="M17 17H3s3-2 3-9a4.67 4.67 0 0 1 .3-1.7"></path><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"></path><line x1="2" y1="2" x2="22" y2="22"></line></svg></span>
        <button
          v-if="agentView && askSeveral && displayStatus !== 'exited' && displayStatus !== 'error'"
          class="multi-answer-btn"
          data-testid="pane-multi-answer"
          :title="$t('arena.answer.header-tooltip')"
          :aria-label="$t('arena.answer.header-button')"
          @click.stop="askSeveral?.()"
        >{{ $t('arena.answer.header-button') }}</button>
        <button
          v-if="agentView && readbackAvailable"
          class="readback-toggle"
          :class="{ on: readback }"
          :aria-pressed="readback ? 'true' : 'false'"
          :title="$t(readback ? 'pane.terminal.readback-on-tooltip' : 'pane.terminal.readback-off-tooltip')"
          @click.stop="emit('toggle-readback')"
        >🔊<span v-if="readbackSpeaking" class="readback-speaking">{{ $t('pane.terminal.readback-speaking') }}</span></button>
        <template v-if="!agentView">
        <span
          v-if="loginExpired"
          v-truncate
          class="login-expired-inline"
          role="button"
          :title="$t('pane.terminal.login-expired-tooltip')"
          @click.stop="emit('fix-login')"
        >{{ $t('pane.terminal.login-expired-badge') }}</span>
        <span
          v-if="switchInterrupted"
          v-truncate
          class="switch-interrupted-inline"
          role="button"
          :title="$t('pane.terminal.switch-interrupted-tooltip', { account: switchInterrupted.account })"
          @click.stop="clearSwitchInterrupted(paneId)"
        >{{ $t('pane.terminal.switch-interrupted-badge') }}</span>
        <span
          v-if="accountCopied"
          v-truncate
          class="account-copied-inline"
          role="button"
          :title="$t('pane.terminal.account-copied-tooltip')"
          @click.stop="clearAccountCopied(paneId)"
        >{{ accountCopied.account ? $t('pane.terminal.account-copied-badge', { account: accountCopied.account }) : $t('pane.terminal.account-copied-badge-other') }}</span>
        <span
          v-if="conversation?.badge"
          v-truncate
          class="session-drift-inline"
          role="button"
          data-testid="conversation-badge"
          :title="conversation.badge === 'newer' ? $t('pane.newer.badge-tooltip') : undefined"
          @click.stop="emit('session-drift')"
        >{{ $t(conversation.badge === 'chosen' ? 'pane.newer.chosen-badge' : 'pane.newer.title') }}</span>
        <span
          v-if="mcpNeverConnected"
          v-truncate
          class="mcp-never-connected-inline"
          role="button"
          :title="$t('pane.terminal.mcp-never-connected-tooltip')"
          @click.stop="reconnectMcp?.()"
        >{{ $t('pane.terminal.mcp-never-connected-badge') }}</span>
        </template>
        <span
          v-if="exitCode != null && (displayStatus === 'exited' || displayStatus === 'error')"
          v-truncate
          class="exit-fault-inline"
          :title="$t('pane.terminal.exit-fault-tooltip', { code: exitCode })"
        >{{ $t('pane.terminal.exit-fault-badge', { code: exitCode }) }}</span>
        <span
          v-if="stuckSince != null && displayStatus !== 'exited' && displayStatus !== 'error'"
          v-truncate
          class="stuck-inline"
          :title="$t('pane.terminal.stuck-tooltip', { minutes: PANE_STUCK_AFTER_MS / 60_000 })"
        >{{ $t('pane.terminal.stuck-badge', { minutes: PANE_STUCK_AFTER_MS / 60_000 }) }}</span>
        <span
          v-if="needsYouMark"
          v-truncate
          class="stuck-inline"
          :title="$t('rescue.problem.hung-busy')"
        >{{ $t('rescue.panel.needs-you') }}</span>
        <span
          v-if="staleConfig?.length && displayStatus !== 'exited' && displayStatus !== 'error'"
          v-truncate
          class="stale-config-inline"
          role="button"
          data-testid="stale-config-badge"
          :title="$t(staleConfig.length > 1
            ? 'pane.terminal.stale-config-tooltip-both'
            : staleConfig[0] === 'mcp'
              ? 'pane.terminal.stale-config-tooltip-mcp'
              : 'pane.terminal.stale-config-tooltip-skills')"
          @click.stop="emit('rebuild')"
        >{{ $t('pane.terminal.stale-config-badge') }}</span>
        <span
          v-if="updateAvailable && !agentView"
          v-truncate
          class="update-available-inline"
          role="button"
          data-testid="update-available-badge"
          :title="$t('pane.terminal.update-available-tooltip', { latest: updateAvailable.latest, version: updateAvailable.version })"
          @click.stop="openCliUpdate?.()"
        >{{ $t('pane.terminal.update-available-badge') }}</span>
        <template v-if="!agentView">
        <span
          v-if="usageLimitHit"
          v-truncate
          class="usage-limit-inline"
          role="button"
          :title="usageLimitUntil != null
            ? $t('pane.terminal.usage-limit-tooltip', { time: formatLoopTime(usageLimitUntil) })
            : $t('pane.terminal.usage-limit-tooltip-unknown')"
          @click.stop="onUsageLimitBadgeClick"
        >{{ usageLimitUntil != null
          ? $t('pane.terminal.usage-limit-badge', { time: formatLoopTime(usageLimitUntil) })
          : $t('pane.terminal.usage-limit-badge-unknown') }}</span>
        <span
          v-if="usageLimitHit && quotaSwitchOffered && !remote"
          v-truncate
          class="usage-limit-switch"
          role="button"
          data-testid="usage-limit-switch"
          :title="$t('account-follow.quota-button-tooltip')"
          @click.stop="emit('quota-switch-account')"
        >{{ $t('account-follow.quota-button') }}</span>
        </template>
        <CliRiskPill
          v-if="cliRisk && cliRiskState?.signals.length && !restoring && onScreen !== false"
          :pane-id="cliRiskPaneId"
          :state="cliRiskState"
          :available="cliRisk.cliRisksAvailable.value"
          :compact="loginExpired && usageLimitHit"
          :act="cliRisk.actOnCliRisk"
          :agent-key="agentKey"
          :workspace-path="workspacePath"
          :spawn="spawnCliRiskAnalysis"
        />
        <PaneGuardBadge :pane-id="paneId" :compact="loginExpired && usageLimitHit" />
        </div>
        <span
          v-truncate
          class="status"
          :data-status="displayStatus"
          :style="statusBadgeVars"
          :title="[statusTooltipKey ? $t(statusTooltipKey) : '', permissionBypass === 'on' ? $t('pane.terminal.bypass-on-tooltip') : ''].filter(Boolean).join('\n')"
        >{{ statusBadgeText }}</span>
        <span
          v-if="permissionBypass === 'off'"
          class="bypass-off"
          data-testid="bypass-off"
          :title="$t('pane.terminal.bypass-off-tooltip')"
        >{{ $t('pane.terminal.bypass-off') }}</span>
        <span
          v-if="terminal.stopIneffective.value && displayStatus !== 'exited' && displayStatus !== 'error'"
          class="stop-ineffective"
          data-testid="stop-ineffective"
          :title="$t('pane.terminal.stop-ineffective-tooltip')"
        >{{ $t('pane.terminal.stop-ineffective') }}</span>
        <template v-if="!agentView">
        <span
          v-if="remote"
          class="remote-account-chip"
          aria-disabled="true"
          data-testid="remote-account-disabled"
          :title="`${$t('remoteDevcontainer.account-disabled-title')}\n${$t('remoteDevcontainer.account-disabled-body')}`"
        >{{ $t('remoteDevcontainer.account-disabled') }}</span>
        <template v-else-if="sshRemote">
        <span
          class="remote-account-chip ssh-chip"
          aria-disabled="true"
          data-testid="ssh-account-chip"
          :title="`${$t('sshRemote.accounts-chip')}\n${$t('sshRemote.accounts-chip-title', { host: sshRemote.host })}`"
        ><svg class="ssh-chip-icon" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="5.5" r="2.5" /><path d="M3.5 13.5c.6-2.6 2.4-4 4.5-4s3.9 1.4 4.5 4" /></svg><span class="ssh-chip-label">{{ $t('sshRemote.accounts-chip') }}</span></span>
        <span
          v-if="sshCli && !SSH_MCP_CLIS.includes(sshCli)"
          class="remote-account-chip ssh-chip"
          data-testid="ssh-no-tools-chip"
          :title="`${$t('sshRemote.no-tools-chip')}\n${$t('sshRemote.no-tools-chip-title', { cli: sshCliLabel, host: sshRemote.host })}`"
        ><svg class="ssh-chip-icon" viewBox="0 0 16 16" aria-hidden="true"><path d="M10.5 2.5a3 3 0 0 0-3.2 4L2.8 11a1.2 1.2 0 0 0 1.7 1.7L9 8.2a3 3 0 0 0 4-3.2l-1.8 1.8-1.7-.4-.4-1.7Z" /><path d="M2.5 2.5l11 11" /></svg><span class="ssh-chip-label">{{ $t('sshRemote.no-tools-chip') }}</span></span>
        </template>
        <template v-else>
        <UsageBadge
          v-if="agentKey"
          data-tour="usage-badge"
          :agent-key="agentKey"
          :cli-profiles="cliProfiles"
          :pane-id="paneId"
          :pane-profile-id="profileId"
          :pane-follow="accountFollow"
          :pane-account-id="accountFollow && runsOnAccount"
          @toggle-pane-follow="emit('toggle-account-follow')"
        />
        <ApiKeyPaneChip v-if="agentKey" :cli-profiles="cliProfiles" :profile-id="runsOnAccount" />
        <span
          v-if="accountFollow === 'fixed'"
          class="account-pin-indicator"
          data-testid="account-pin-indicator"
          role="img"
          :title="$t('account-follow.pinned-indicator-tooltip')"
          :aria-label="$t('account-follow.pinned-indicator-label')"
        >📌</span>
        <button
          v-if="switchPending && !conversationMark && !needsYouMark"
          type="button"
          class="account-pending-indicator"
          data-testid="account-pending-indicator"
          :data-state="switchPending.state"
          :title="$t(SWITCH_PENDING_TEXT[switchPending.state], { account: switchPending.account })"
          @click.stop="switchPending.press()"
          @dblclick.stop
        >{{ $t(switchPending.state === 'background-stopped' ? 'cli-account.pending-stopped-label' : 'cli-account.pending-label') }}</button>
        <ComposerChip
          v-if="switchCli"
          :label="cliLabel"
          :title="$t('paneCliSwitch.button-tooltip')"
          :aria-label="$t('paneCliSwitch.title', { name: cliLabel })"
          interactive
          data-testid="pane-switch-cli"
          @click.stop="switchCli()"
          @dblclick.stop
        />
        <RichModelChip v-if="agentKey && switchCli" in-title-bar @click.stop @dblclick.stop />
        </template>
        </template>
        <template v-if="!agentView">
        <span
          v-if="loopActive"
          v-truncate
          class="loop-inline"
          :class="{ waiting: loopWaitUntil != null }"
          role="button"
          :title="$t(loopBadge.titleKey, { time: loopBadge.time })"
          @click="onLoopBadgeClick"
        >{{ loopBadge.textKey ? $t(loopBadge.textKey, { time: loopBadge.time }) : '∞ Loop' }}</span>
        <PromptSkillPicker
          v-if="displayStatus !== 'exited' && displayStatus !== 'error' && (!loopActive || castableSkills.length > 0)"
          :skills="castableSkills"
          @cast="(id: string) => emit('toggle-loop', id)"
          @active="(v: boolean) => (skillMenuActive = v)"
        >
          <button
            class="loop-btn"
            @click.stop="!loopActive && emit('toggle-loop')"
            :aria-label="$t('pane.terminal.loop-tooltip')"
          >∞</button>
        </PromptSkillPicker>
        </template>
        <button
          v-if="!agentView && readbackAvailable"
          class="readback-toggle"
          :class="{ on: readback }"
          :aria-pressed="readback ? 'true' : 'false'"
          :title="$t(readback ? 'pane.terminal.readback-on-tooltip' : 'pane.terminal.readback-off-tooltip')"
          @click.stop="emit('toggle-readback')"
        >🔊<span v-if="readbackSpeaking" class="readback-speaking">{{ $t('pane.terminal.readback-speaking') }}</span></button>
        <div class="header-actions">
        <div
          v-if="agentKey && agentKey !== 'terminal'"
          class="rich-toggle"
          role="group"
          data-testid="rich-toggle"
          :aria-label="$t('pane.rich.group')"
          :title="richSupported ? undefined : $t('pane.rich.unsupported')"
        >
          <button
            type="button"
            :class="{ active: !richMode || !richSupported }"
            :aria-pressed="!richMode || !richSupported ? 'true' : 'false'"
            :disabled="!richSupported"
            :title="richSupported ? $t('pane.rich.terminal-title') : undefined"
            data-testid="rich-toggle-terminal"
            @click.stop="richMode = false"
          >{{ $t('pane.rich.terminal') }}</button>
          <button
            type="button"
            :class="{ active: richMode && richSupported }"
            :aria-pressed="richMode && richSupported ? 'true' : 'false'"
            :disabled="!richSupported"
            :title="richSupported ? $t('pane.rich.rich-title') : undefined"
            data-testid="rich-toggle-rich"
            @click.stop="richMode = true"
          >{{ $t('pane.rich.rich') }}</button>
        </div>
        <PaneChannelButton :pane-id="paneId" :pane-name="title" :agent-key="agentKey" />
        <template v-if="!agentView">
        <button
          v-if="rebuildVisible"
          class="rebuild-btn"
          :disabled="rebuilding || !canRebuild"
          @click.stop="emit('rebuild')"
          v-icon-tip="{
            label: $t('iconTip.rebuild'),
            command: 'workbench.action.rebuildFocusedPane',
            desc: canRebuild ? $t('iconTip.rebuild-desc') : $t('pane.terminal.rebuild-tooltip-disabled'),
          }"
          :aria-label="canRebuild ? $t('pane.terminal.rebuild-tooltip') : $t('pane.terminal.rebuild-tooltip-disabled')"
        ><RebuildIcon /></button>
        <button class="minimize-btn" @click.stop="emit('minimize')" v-icon-tip="$t('pane.terminal.minimize-tooltip')">⊟</button>
        </template>
        <button
          v-if="!agentView"
          ref="moreBtnRef"
          type="button"
          class="header-more"
          data-testid="header-more"
          aria-haspopup="menu"
          :aria-controls="moreMenuId"
          :aria-expanded="moreMenuPos ? 'true' : 'false'"
          :aria-label="$t('pane.terminal.more-menu.label')"
          v-icon-tip="$t('pane.terminal.more-menu.label')"
          @click.stop="toggleMoreMenu"
          @dblclick.stop
        >⋯</button>
        <Teleport to="body">
          <div
            v-if="moreMenuPos"
            :id="moreMenuId"
            ref="moreMenuRef"
            class="more-menu"
            role="menu"
            data-testid="header-more-menu"
            :aria-label="$t('pane.terminal.more-menu.label')"
            :style="{ right: `${moreMenuPos.right}px`, top: `${moreMenuPos.top}px` }"
            @keydown="onMoreMenuKey"
            @mousedown.stop
            @click.stop
          >
            <button
              v-if="rolePickerShown"
              type="button"
              class="more-menu-item"
              role="menuitem"
              aria-haspopup="menu"
              data-testid="more-menu-role"
              @click="fromMoreMenu(toggleRoleMenu)"
            ><span class="more-menu-text">{{ $t('pipelineEditor.inspector.role') }}</span><span v-if="roleKey" v-truncate class="more-menu-key more-menu-role">{{ roleLabel }}</span></button>
            <button
              v-if="askSeveral && displayStatus !== 'exited' && displayStatus !== 'error'"
              type="button"
              class="more-menu-item"
              role="menuitem"
              data-testid="more-menu-ask-several"
              @click="fromMoreMenu(() => askSeveral?.())"
            >{{ $t('arena.answer.header-button') }}</button>
            <button
              v-if="headerFolded && richMode && richSupported"
              type="button"
              class="more-menu-item"
              role="menuitem"
              data-testid="more-menu-reload"
              @click="fromMoreMenu(() => richViewRef?.reload())"
            >{{ $t('pane.rich.reload') }}</button>
            <button
              v-if="conversation"
              type="button"
              class="more-menu-item"
              role="menuitem"
              data-testid="more-menu-switch-conversation"
              @click="fromMoreMenu(conversation.switchTo)"
            >{{ $t('pane.newer.switch') }}</button>
            <button
              type="button"
              class="more-menu-item"
              role="menuitemcheckbox"
              :aria-checked="muted ? 'true' : 'false'"
              data-testid="more-menu-mute"
              @click="fromMoreMenu(() => emit('toggle-mute'))"
            ><span class="more-menu-text">{{ $t('pane.terminal.more-menu.mute') }}</span><span class="more-menu-key" aria-hidden="true">{{ muted ? '✓' : '' }}</span></button>
          </div>
        </Teleport>
        </div>
        <template v-if="agentView">
        <span
          v-if="agentNextRun"
          class="agent-sched-inline"
          data-testid="agent-next-schedule"
          :title="$t('agentPane.header.next-schedule-title', agentNextRun)"
        >{{ $t('agentPane.header.next-schedule', { time: agentNextRun.time }) }}</span>
        <button
          v-if="agentNarrow && agentFoldedBadges > 0"
          type="button"
          class="agent-more-badges"
          data-testid="agent-more-badges"
          :aria-expanded="agentBadgesOpen ? 'true' : 'false'"
          :title="$t('agentPane.header.more-badges', { n: agentFoldedBadges })"
          :aria-label="$t('agentPane.header.more-badges', { n: agentFoldedBadges })"
          @click.stop="agentBadgesOpen = !agentBadgesOpen"
        >…</button>
        </template>
      </div>
      <div v-if="agentView" class="header-sub" data-testid="agent-sub" v-truncate>{{ agentSubLine }}</div>
      <div v-else-if="sshRemote" class="header-sub" data-testid="ssh-sub" v-truncate>{{ $t('sshRemote.sub', { target: sshLabel }) }}</div>
      <div v-else-if="remote" class="header-sub" data-testid="remote-sub" v-truncate>{{ $t('remoteDevcontainer.sub', { cli: remoteCliLabel, host: remote.host, container: remote.container }) }}</div>
      <div v-else-if="subtitle" class="header-sub" v-truncate>{{ subtitle }}</div>
      <div
        v-if="commanderBody"
        v-truncate
        class="header-sub commander-identity"
        role="button"
        data-testid="commander-identity"
        :title="$t('commander.identity.tooltip')"
        @click.stop="commanders.openDrawer(commanderBody.id)"
        @dblclick.stop
      ><span v-truncate class="commander-identity-text">{{ commanderIdentityLine }}</span><span class="commander-identity-settings">⚙ {{ $t('commander.identity.settings') }}</span></div>
    </header>
    <div
      ref="containerRef"
      class="xterm-host"
      :class="{ 'drag-over': isDragOver, 'cli-drag-over': isCliDragOver, 'plan-drag-over': isPlanDragOver, 'alt-buffer': terminal.isAltBuffer.value, 'agent-with-panel': agentView && !agentPanelCollapsed, 'agent-panel-folded': agentView && agentPanelCollapsed }"
      :data-pane-id="paneId"
      @mousedown.left="emit('set-focus')"
      @contextmenu.prevent="onTerminalContextMenu"
      @dragover.prevent="onTerminalDragOver"
      @dragenter.prevent="onTerminalDragOver"
      @dragleave="onTerminalDragLeave"
      @drop.prevent="onTerminalDrop"
    ></div>
    <!-- Sibling of .xterm-host, never inside it (xterm owns that subtree). -->
    <RichOutputView
      v-if="richMode && richSupported"
      ref="richViewRef"
      :anchor-turn-id="richAnchorTurnId"
      :style="{ top: richTop + 'px' }"
      :turns="richTurnList"
      :pane-id="paneId"
      @mousedown.left="emit('set-focus')"
    >
      <!-- The title bar's account badge again, first under the input box. -->
      <template #meta-start>
        <UsageBadge
          v-if="agentKey && !agentView && !remote && !sshRemote"
          :agent-key="agentKey"
          :cli-profiles="cliProfiles"
          :pane-id="paneId"
          :pane-profile-id="profileId"
          :pane-follow="accountFollow"
          :pane-account-id="accountFollow && runsOnAccount"
          @toggle-pane-follow="emit('toggle-account-follow')"
        />
      </template>
    </RichOutputView>
    <!-- Sibling of .xterm-host, never inside it (xterm owns that subtree). -->
    <AgentControlPanel
      v-if="agentView"
      :style="{ top: agentPanelTop + 'px' }"
      :pane-id="paneId"
      :pane-name="title"
      :agent-key="agentKey"
      :display-status="displayStatus"
      :collapsed="agentPanelCollapsed"
      @toggle="toggleAgentPanel"
    />
    <!-- Changes this pane's agent asked for, waiting for the user. Sibling of
         .xterm-host, never inside it (xterm owns that subtree). -->
    <div
      v-if="changeRequests?.length && changeRequestActions"
      class="pane-change-requests"
      :style="{ '--change-top': changeTop + 'px', '--change-name-bottom': changeNameBottom + 'px' }"
      data-testid="pane-change-requests"
    >
      <div class="pane-change-list">
        <ChangeRequestCard
          v-for="entry in changeRequests"
          :key="entry.request.request_id"
          :entry="entry"
          :actions="changeRequestActions"
          variant="pane"
        />
      </div>
    </div>
    <NewerConversationCard
      v-if="conversation?.card"
      :key="conversation.card.entry.current.session_id"
      :pane-id="paneId"
      :card="conversation.card"
      :running="conversation.running"
      @choose="conversation.choose"
      @keep="conversation.keep"
      @more="conversation.more"
      @close="conversation.close"
    />
    <!-- Backend down: a frozen pane is indistinguishable from a thinking CLI,
         and keystrokes are refused while it shows (see inputTransportReady).
         Deliberately a banner, not a cover: the history stays readable and
         selectable, since nothing about it stopped being true. -->
    <div v-if="disconnectedNotice" class="disconnected-banner" role="status" aria-live="polite">
      <span class="disconnected-dot" />
      <span class="disconnected-text" v-truncate>{{ disconnectedNotice }}</span>
    </div>
    <!-- A restore withheld this pane's stored command (a fresh start brought in a
         command Navide did not compose). It is shown, never run: a plain banner,
         same sibling-of-.xterm-host placement as the banners above, and NOT gated
         by the pane's surface so every pane kind shows it the same way. -->
    <div v-if="showWithheldCommand" class="withheld-command" role="status" data-copy-skip data-testid="restore-withheld-command">
      <p class="withheld-command-note">{{ $t(withheldNoteKey) }}</p>
      <pre class="withheld-command-text" data-testid="restore-withheld-command-text">{{ withheldCommandDisplay }}</pre>
      <div class="withheld-command-actions">
        <button v-if="restoreWithheldRetryable" type="button" class="primary" data-testid="restore-withheld-retry" :disabled="restoreWithheldRetrying" @click.stop="restoreWithheldRetry?.()">{{ $t('pane.restoreWithheld.retry') }}</button>
        <button type="button" :class="{ primary: !restoreWithheldRetryable }" data-testid="restore-withheld-copy" @click.stop="copyWithheldCommand">{{ $t('pane.restoreWithheld.copy') }}</button>
        <button type="button" data-testid="restore-withheld-dismiss" @click.stop="restoreWithheldDismiss?.()">{{ $t('pane.restoreWithheld.dismiss') }}</button>
      </div>
    </div>
    <!-- Remote container pane: its CLI ended (usually the ssh link). Same
         sibling-of-.xterm-host placement as the banner above. -->
    <div v-if="remote && remoteDownAt != null" class="remote-disconnected" role="status" data-testid="remote-disconnected">
      <div class="remote-disc-head">
        <strong>{{ $t('remoteDevcontainer.disconnected-title', { host: remote.host }) }}</strong>
        <span class="remote-disc-ago">{{ $t('remoteDevcontainer.disconnected-ago', { seconds: remoteDownSeconds }) }}</span>
      </div>
      <p class="remote-disc-body">{{ $t('remoteDevcontainer.disconnected-body') }}</p>
      <div class="remote-actions">
        <button type="button" class="primary" data-testid="remote-reconnect" @click.stop="remoteReconnect?.()">{{ $t('remoteDevcontainer.reconnect') }}</button>
        <button type="button" data-testid="remote-close-pane" @click.stop="remoteClosePane?.()">{{ $t('remoteDevcontainer.close-pane') }}</button>
      </div>
    </div>
    <div v-else-if="sshDown" class="remote-disconnected" role="status" data-testid="ssh-disconnected">
      <div class="remote-disc-head">
        <strong>{{ sshExitCode === 255 ? $t('sshRemote.lost-title', { host: sshRemote!.host }) : $t('sshRemote.ended-title', { host: sshRemote!.host }) }}</strong>
      </div>
      <p v-if="ssh.reason.value" class="remote-disc-body" data-testid="ssh-banner-reason">{{ $t(`sshRemote.reason-${ssh.reason.value}`, { host: sshRemote!.host }) }}</p>
      <p v-if="ssh.busy.value" class="remote-disc-body" data-testid="ssh-retrying">{{ $t('sshRemote.reconnecting') }}</p>
      <p v-else-if="sshRetryInSeconds != null" class="remote-disc-body" data-testid="ssh-retry-in">{{ $t('sshRemote.retry-in', { seconds: sshRetryInSeconds }) }}</p>
      <div class="remote-actions">
        <button type="button" class="primary" data-testid="ssh-reconnect" :disabled="ssh.busy.value" @click.stop="ssh.reconnectNow()">{{ $t('sshRemote.reconnect') }}</button>
        <button type="button" data-testid="ssh-close-pane" @click.stop="remoteClosePane?.()">{{ $t('sshRemote.close-pane') }}</button>
      </div>
    </div>
    <div v-else-if="sshRemote && sshResumeMissed" class="remote-login" role="status" data-testid="ssh-resume-missed">
      <p class="remote-login-note">{{ $t('sshRemote.resume-missed') }}</p>
      <div class="remote-actions">
        <button type="button" data-testid="ssh-resume-missed-dismiss" @click.stop="sshResumeMissedDismiss?.()">{{ $t('sshRemote.dismiss') }}</button>
      </div>
    </div>
    <div v-else-if="remote && loginCardOpen" class="remote-login" role="dialog" data-testid="remote-login-card" :aria-label="$t('remoteDevcontainer.login-title', { cli: remoteCliLabel })">
      <strong class="remote-login-title">{{ $t('remoteDevcontainer.login-title', { cli: remoteCliLabel }) }}</strong>
      <template v-if="loginStepsOpen">
        <ol class="remote-login-steps">
          <li>{{ $t('remoteDevcontainer.login-step1') }}</li>
          <li>{{ $t('remoteDevcontainer.login-step2') }}</li>
          <li>{{ $t('remoteDevcontainer.login-step3') }}</li>
        </ol>
        <p v-if="remote.cli === 'codex'" class="remote-login-note">{{ $t('remoteDevcontainer.login-codex') }}</p>
      </template>
      <p class="remote-login-note">{{ $t('remoteDevcontainer.login-note') }}</p>
      <div class="remote-actions">
        <button v-if="!loginStepsOpen" type="button" data-testid="remote-login-help" @click.stop="loginStepsOpen = true">{{ $t('remoteDevcontainer.login-help') }}</button>
        <button type="button" class="primary" data-testid="remote-login-done" @click.stop="dismissLoginCard">{{ $t('remoteDevcontainer.login-done') }}</button>
      </div>
    </div>
    <!-- A local CLI that did not start, retried automatically: say so in the
         user's words while it retries, and offer Restart once it gave up. -->
    <div v-if="!remote && !sshRemote && terminal.spawnRetry?.value" class="disconnected-banner" role="status" aria-live="polite" data-testid="spawn-retrying">
      <span class="disconnected-dot" />
      <span class="disconnected-text" v-truncate>{{ $t('pane.terminal.spawn-retrying', { attempt: terminal.spawnRetry.value.attempt, max: terminal.spawnRetry.value.max }) }}</span>
    </div>
    <div v-else-if="!remote && !sshRemote && terminal.spawnGaveUp?.value && displayStatus === 'error'" class="remote-disconnected" role="status" data-testid="spawn-failed">
      <div class="remote-disc-head">
        <strong>{{ $t('pane.terminal.spawn-failed-title') }}</strong>
      </div>
      <p class="remote-disc-body">{{ $t('pane.terminal.spawn-failed-body') }}</p>
      <div class="remote-actions">
        <button type="button" class="primary" data-testid="spawn-restart" @click.stop="restartFailedSpawn">{{ $t('pane.terminal.spawn-restart') }}</button>
      </div>
    </div>
    <div v-if="terminal.startHeld?.value?.state === 'waiting'" class="disconnected-banner" role="status" aria-live="polite" data-testid="start-waiting">
      <span class="disconnected-dot" />
      <span class="disconnected-text" v-truncate>{{ $t('pane.terminal.start-waiting') }}</span>
    </div>
    <div v-else-if="terminal.startHeld?.value" class="remote-disconnected" role="status" data-testid="start-declined">
      <div class="remote-disc-head">
        <strong>{{ $t('pane.terminal.start-declined') }}</strong>
      </div>
      <div class="remote-actions">
        <button type="button" class="primary" data-testid="start-again" @click.stop="restartRefused">{{ $t('pane.terminal.spawn-restart') }}</button>
      </div>
    </div>
    <!-- Optional-chained: the pane's tests stub useTerminal with partial objects. -->
    <div
      v-if="terminal.optionSelectHint?.value"
      class="select-hint"
      :class="{ 'hint-raised': showContinueButton }"
      aria-live="polite"
    >
      {{ $t('pane.terminal.option-select-hint', { key: selectModifierLabel }) }}
    </div>
    <!-- Sibling of .xterm-host, never inside it: everything under the host
         belongs to xterm's renderer. Same placement as .select-hint. -->
    <button
      v-if="showContinueButton"
      class="continue-btn"
      :class="{ 'continue-btn--rich': richMode && richSupported }"
      type="button"
      :title="$t('pane.terminal.continue-tooltip')"
      @click.stop="emit('continue-resume')"
    >
      {{ $t('pane.terminal.continue') }}
    </button>
    <div v-if="isPreparing" class="prep-overlay" aria-live="polite">
      <div class="prep-panel">
        <div class="prep-spinner" />
        <div class="prep-text" v-truncate>{{ preparingLabel || 'Preparing CLI' }}</div>
      </div>
    </div>
    <RestoredPanePlaceholder
      v-if="restoring && !terminal.startHeld?.value && displayStatus !== 'exited' && displayStatus !== 'error'"
      class="restoring-overlay"
      :pane-id="paneId"
      :title="title"
      :subtitle="subtitle"
      :pipe-tag="pipeTag"
      :is-focus="isFocus"
      realizing
      @minimize="emit('minimize')"
      @context-menu="emit('context-menu', $event)"
    />
  </div>
</template>

<style scoped>
.pane {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  background: var(--bg-base);
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-xs);
  overflow: hidden;
  position: relative;
}
.pipe-tag {
  font-size: var(--font-3xs);
  font-weight: 700;
  background: var(--accent-subtle);
  color: var(--accent-fg);
  padding: 1px 5px;
  border-radius: var(--radius-xs);
  flex-shrink: 0;
}
.pane:focus-within {
  border-color: var(--accent-emphasis);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--accent-emphasis) 20%, transparent);
}
.pane.pane-focus {
  border-color: var(--accent-focus);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent-focus) 27%, transparent);
}
.pane.pane-focus .pane-header {
  background: var(--bg-elevated);
}
.pane.pane-selected {
  border-color: var(--accent-focus);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent-focus) 45%, transparent);
}
.pane.pane-selected .pane-header {
  background: color-mix(in srgb, var(--accent-focus) 18%, var(--bg-elevated));
}
.pane.pane-focus.pane-selected {
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent-focus) 32%, transparent),
    inset 0 0 0 1px color-mix(in srgb, var(--accent-focus) 30%, transparent);
}
.pane.pane-focus.pane-selected .pane-header {
  background: color-mix(in srgb, var(--accent-focus) 14%, var(--bg-elevated));
}
.minimize-btn,
.rebuild-btn {
  position: absolute;
  top: 5px;
  z-index: 10;
}
/* The chat-channel connect button sits in the header row but is the same
   icon button as its two corner neighbours. */
.minimize-btn,
.rebuild-btn,
.header-main :deep(.pch-btn) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  background: none;
  border: none;
  color: var(--text-secondary);
  font-size: var(--font-md);
  cursor: pointer;
  box-sizing: border-box;
  padding: 0;
  line-height: 1;
  border-radius: var(--radius-xs);
  opacity: 1;
  transition: color 0.15s, background-color 0.15s;
}
.minimize-btn {
  right: 6px;
}
.rebuild-btn {
  right: 26px;
}
.rebuild-btn svg,
.header-main :deep(.pch-btn svg) {
  width: 14px;
  height: 14px;
}
.minimize-btn:hover,
.rebuild-btn:hover:not(:disabled),
.header-main :deep(.pch-btn:hover) {
  color: var(--text-primary);
  background: var(--bg-muted);
}
.minimize-btn:focus-visible,
.rebuild-btn:focus-visible,
.header-main :deep(.pch-btn:focus-visible) {
  outline: none;
  box-shadow: inset 0 0 0 2px var(--accent-focus);
}
.rebuild-btn:disabled {
  opacity: 0.4;
  cursor: default;
}
/* In flow, a 20px button would make the header row taller than the badges. */
.header-main :deep(.pch-btn) {
  flex-shrink: 0;
  margin: -3px 0;
}
/* An unhearted pane's heart shows only while the pointer is over the header. */
.pane-header:hover :deep(.pane-fav-heart) {
  opacity: 1;
}
.pane-header {
  container: cli-pane-header / inline-size;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 1px;
  padding: 5px 52px 5px 12px;
  background: var(--bg-subtle);
  border-bottom: 1px solid var(--border-muted);
  font-size: var(--font-xs);
  color: var(--text-primary);
}
/* Reorder drop target feedback, matching .tab-btn.drag-over in StageTabBar.vue. */
.rich-toggle {
  display: inline-flex;
  flex: none;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  overflow: hidden;
}
.rich-toggle button {
  border: none;
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--font-3xs);
  padding: 1px 6px;
  cursor: pointer;
}
.rich-toggle button + button { border-left: 1px solid var(--border-default); }
.rich-toggle button.active { background: var(--accent-subtle); color: var(--text-primary); }
.rich-toggle button:disabled { cursor: default; opacity: 0.6; }
.pane-header.drag-over {
  background: var(--accent-subtle);
  box-shadow: inset 0 0 0 2px var(--accent-focus);
}
.header-main {
  display: flex;
  align-items: center;
  gap: 8px;
}
.header-sub {
  font-size: var(--font-3xs);
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-bright);
  font-weight: 600;
}
/* Auto-name marker: quiet enough to ignore while scanning the header, present
   enough to answer "did I name this?" without hovering. */
.auto-name-mark {
  font-size: 0.75em;
  line-height: 1;
  opacity: 0.45;
  /* Pulls back most of .header-main's 8px gap: the mark belongs to the title,
     and at a full gap it reads as a separate badge. */
  margin-left: -6px;
  flex-shrink: 0;
  cursor: default;
  user-select: none;
}
.title-edit {
  font: inherit;
  font-weight: 600;
  color: var(--text-primary);
  background: var(--bg-base);
  border: 1px solid var(--accent-emphasis);
  border-radius: var(--radius-xs);
  padding: 1px 5px;
  min-width: 0;
  outline: none;
}
.commander-chip {
  /* Gives way before the pane name and the buttons do. Flex shrinks items in
     proportion to factor × width, so an ordinary factor would still wrap the
     title; this one takes nearly all of the shortfall, down to the ◎ mark. */
  min-width: 26px;
  max-width: 140px;
  flex-shrink: 1000;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--font-3xs);
  color: var(--done-fg);
  background: color-mix(in srgb, var(--done-fg) 14%, transparent);
  border: 1px solid color-mix(in srgb, var(--done-fg) 45%, transparent);
  border-radius: 999px;
  padding: 1px 7px;
  cursor: pointer;
}
.role-menu {
  position: fixed;
  z-index: var(--z-popover);
  display: flex;
  flex-direction: column;
  min-width: 140px;
  max-height: 320px;
  overflow-y: auto;
  padding: 4px;
  background: var(--bg-overlay);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-popover);
}
.role-menu-item {
  text-align: left;
  background: none;
  border: none;
  border-radius: var(--radius-xs);
  padding: 4px 8px;
  font-size: var(--font-xs);
  color: var(--text-primary);
  cursor: pointer;
  white-space: nowrap;
}
.role-menu-item:hover { background: var(--bg-muted); }
.role-menu-item.current { color: var(--accent-fg, var(--text-primary)); font-weight: 600; }
.commander-state-chip {
  min-width: 0;
  max-width: 96px;
  flex-shrink: 2000;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: var(--font-3xs);
  padding: 1px 7px;
  line-height: normal;
  cursor: pointer;
}
/* On an agent pane the chips are extra: a header with no room for them drops
   them rather than squeeze the title or the buttons. The state goes first,
   then the commander; both stay in the sidebar row and the commander's
   detail. A CLI pane shows them in its hint row, which wraps. */
@container cli-pane-header (max-width: 640px) {
  .pane-agent .commander-state-chip { display: none; }
}
@container cli-pane-header (max-width: 520px) {
  .pane-agent .commander-chip { display: none; }
}
.commander-identity {
  display: flex;
  gap: 8px;
  min-width: 0;
  color: var(--done-fg);
  cursor: pointer;
}
.commander-identity-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.commander-identity-settings {
  flex-shrink: 0;
  color: var(--text-secondary);
}
.commander-identity:hover .commander-identity-settings { color: var(--text-primary); }
.commander-inline {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--attention-fg);
  background: var(--attention-subtle);
  border: 1px solid var(--attention-muted);
  border-radius: 999px;
  padding: 1px 6px;
  letter-spacing: 0.2px;
  white-space: nowrap;
  flex-shrink: 0;
}
.queued-inline {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--text-secondary);
  border: 1px solid var(--border-default);
  border-radius: 999px;
  padding: 1px 6px;
  white-space: nowrap;
  flex-shrink: 0;
}
.loop-inline {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--success-fg);
  background: var(--success-subtle);
  border: 1px solid var(--success-emphasis);
  border-radius: var(--radius-xs);
  padding: 1px 6px;
  letter-spacing: 0.2px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}
.loop-inline:hover {
  border-color: var(--success-fg);
}
.loop-inline.waiting {
  opacity: 0.55;
  cursor: pointer;
}
.loop-inline.waiting:hover {
  opacity: 1;
  border-color: var(--success-fg);
}
.muted-inline {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  color: var(--text-muted);
  cursor: pointer;
}
.muted-inline:hover {
  color: var(--text-primary);
}
.multi-answer-btn {
  flex-shrink: 0;
  padding: 0 6px;
  border: 1px solid var(--border-default);
  border-radius: 99px;
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--font-3xs);
  line-height: 16px;
  white-space: nowrap;
  cursor: pointer;
}
.multi-answer-btn:hover { color: var(--text-primary); background: var(--bg-subtle); }
.readback-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: 99px;
  background: transparent;
  font-size: var(--font-3xs);
  line-height: 16px;
  cursor: pointer;
  opacity: 0.4;
  filter: grayscale(1);
}
.readback-toggle:hover { opacity: 0.8; }
.readback-toggle.on {
  opacity: 1;
  filter: none;
  color: var(--accent-fg);
  background: var(--accent-subtle);
  border-color: var(--accent-muted);
  font-weight: 600;
}
.login-expired-inline {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--attention-fg);
  background: var(--attention-subtle);
  border: 1px solid var(--attention-muted);
  border-radius: var(--radius-xs);
  padding: 1px 6px;
  letter-spacing: 0.2px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}
.login-expired-inline:hover {
  border-color: var(--attention-fg);
}
.switch-interrupted-inline,
.session-drift-inline,
.account-copied-inline {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--attention-fg);
  background: var(--attention-subtle);
  border: 1px solid var(--attention-muted);
  border-radius: var(--radius-xs);
  padding: 1px 6px;
  letter-spacing: 0.2px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}
.switch-interrupted-inline:hover,
.session-drift-inline:hover,
.account-copied-inline:hover {
  border-color: var(--attention-fg);
}
.mcp-never-connected-inline {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--attention-fg);
  background: var(--attention-subtle);
  border: 1px solid var(--attention-muted);
  border-radius: var(--radius-xs);
  padding: 1px 6px;
  letter-spacing: 0.2px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}
/* A non-zero exit of the agent CLI: informational, so not clickable. */
.exit-fault-inline {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--danger-fg);
  background: var(--danger-subtle);
  border: 1px solid var(--danger-muted);
  border-radius: var(--radius-xs);
  padding: 1px 6px;
  white-space: nowrap;
  flex-shrink: 0;
}
/* A turn in flight with no sign of life: a reminder, so not clickable. */
.stuck-inline {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--attention-fg);
  background: var(--attention-subtle);
  border: 1px solid var(--attention-muted);
  border-radius: var(--radius-xs);
  padding: 1px 6px;
  white-space: nowrap;
  flex-shrink: 0;
}
/* Started before an MCP or skills change: a quiet notice, clickable to rebuild. */
/* A newer CLI release exists. Same quiet look as the stale-config badge. */
.stale-config-inline,
.update-available-inline {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--text-secondary);
  background: var(--bg-subtle);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  padding: 1px 6px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}
/* Quota exhausted. Deliberately louder than the login badge. Clicking it
   (after a confirm) dismisses the flag, e.g. when it is stale or moot. */
.usage-limit-inline {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--danger-fg);
  background: var(--danger-deep);
  border: 1px solid var(--danger-fg);
  border-radius: var(--radius-xs);
  padding: 1px 6px;
  letter-spacing: 0.2px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}
/* Beside the account badge when the pane is fixed to its account's own
   config dir; following (the default) shows nothing. The toggle is in the
   badge's popover. */
.account-pin-indicator {
  flex-shrink: 0;
  font-size: var(--font-3xs);
  line-height: 1;
  cursor: default;
}
.account-pending-indicator {
  flex-shrink: 0;
  padding: 0;
  border: 0;
  background: none;
  color: var(--text-secondary);
  font-size: var(--font-3xs);
  line-height: 1;
  white-space: nowrap;
  cursor: default;
}
.account-pending-indicator[data-state^='background'] { cursor: pointer; }
/* Beside the quota badge, with the follow-switch flag on: reopen the pane
   on another account. Quieter than the badge it sits next to. */
.remote-badge {
  flex: none;
  padding: 0 6px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  color: var(--text-secondary);
  font-size: var(--font-3xs, 10px);
  line-height: 16px;
  white-space: nowrap;
  cursor: pointer;
}
.remote-badge:hover { color: var(--text-primary); }
.remote-account-chip {
  flex: none;
  padding: 0 6px;
  border: 1px dashed var(--border-default);
  border-radius: var(--radius-sm);
  color: var(--text-secondary);
  font-size: var(--font-3xs, 10px);
  line-height: 16px;
  white-space: nowrap;
  opacity: 0.7;
  cursor: help;
}
/* SSH chips sit beside the status badge in a header that a three-column grid
   leaves narrow; below the width CliRiskPill collapses at they keep only their
   icon and the title still carries the full text. */
.ssh-chip { display: inline-flex; align-items: center; gap: 3px; }
.ssh-chip-icon { width: 11px; height: 11px; flex-shrink: 0; fill: none; stroke: currentColor; stroke-width: 1.4; stroke-linecap: round; stroke-linejoin: round; }
@container cli-pane-header (max-width: 620px) {
  .ssh-chip { padding: 0 3px; }
  .ssh-chip-label { display: none; }
}
.remote-disconnected,
.remote-login {
  position: absolute;
  left: 12px;
  right: 12px;
  /* Clears the grid's layout bar (App.vue), which floats over this corner. */
  bottom: 48px;
  /* A short pane's card reaches over the header, up to the pane's name, and
     scrolls; z-index 10 puts it over the header's corner buttons. */
  max-height: calc(100% - 48px - 34px);
  overflow-y: auto;
  box-sizing: border-box;
  z-index: 10;
  padding: 10px 12px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-md, 8px);
  background: var(--bg-base);
  box-shadow: var(--shadow-modal);
  color: var(--text-primary);
  font-size: 12px;
}
.remote-disconnected { border-color: var(--danger-fg, #cf222e); }
.remote-disc-head { display: flex; gap: 8px; align-items: baseline; }
.remote-disc-ago { color: var(--text-secondary); }
.remote-disc-body,
.remote-login-note { margin: 6px 0 0; color: var(--text-secondary); }
.remote-login-title { display: block; }
.remote-login-steps { margin: 6px 0 0; padding-left: 18px; }
/* Held at the bottom of the card while the rest scrolls; over its padding, so
   that nothing shows under the buttons. */
.remote-actions,
.withheld-command-actions {
  position: sticky;
  bottom: -10px;
  display: flex;
  justify-content: flex-end;
  gap: min(8px, 3%);
  margin: 8px 0 -10px;
  padding-bottom: 10px;
  background: var(--bg-base);
}
.remote-actions button {
  min-height: 26px;
  padding: 0 min(10px, 3%);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-primary);
  cursor: pointer;
}
.remote-actions button.primary { background: var(--accent-emphasis, var(--accent-focus)); border-color: transparent; color: var(--text-on-emphasis); }
.withheld-command {
  position: absolute;
  left: 12px;
  right: 12px;
  /* Clears the grid's layout bar (App.vue), which floats over this corner. */
  bottom: 48px;
  max-height: calc(100% - 48px - 34px);
  overflow-y: auto;
  box-sizing: border-box;
  z-index: 10;
  padding: 10px 12px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-md, 8px);
  background: var(--bg-base);
  box-shadow: var(--shadow-modal);
  color: var(--text-primary);
  font-size: 12px;
}
.withheld-command-note { margin: 0; color: var(--text-primary); }
.withheld-command-text {
  margin: 6px 0 0;
  padding: 6px 8px;
  max-height: 126px; /* cuts a line in half, so a longer command shows there is more */
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-all;
  font-family: var(--font-mono, monospace);
  font-size: 11px;
  color: var(--text-secondary);
  background: var(--bg-subtle);
  border-radius: var(--radius-sm);
}
.withheld-command-actions button {
  min-height: 26px;
  padding: 0 min(10px, 3%);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-primary);
  cursor: pointer;
}
.withheld-command-actions button.primary { background: var(--accent-emphasis, var(--accent-focus)); border-color: transparent; color: var(--text-on-emphasis); }
.usage-limit-switch {
  font-size: var(--font-3xs);
  font-weight: 600;
  color: var(--danger-fg);
  border: 1px solid var(--danger-fg);
  border-radius: var(--radius-xs);
  padding: 1px 6px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}
.loop-btn {
  font-size: var(--font-3xs);
  line-height: 1.4;
  background: transparent;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-xs);
  color: var(--text-secondary);
  padding: 1px 6px;
  cursor: pointer;
  flex-shrink: 0;
  opacity: 0.7;
}
.loop-btn:hover {
  opacity: 1;
  color: var(--success-fg);
  border-color: var(--success-emphasis);
}
/* Each rule is the DEFAULT colour of its status, and stays the whole story
 * until the user recolours that status in Settings; only then does the badge
 * carry --status-badge-bg/-fg inline and win the var() fallback. Keeping the
 * defaults here rather than moving them into the palette means a pane still
 * paints correctly with no settings loaded at all. */
.status {
  margin-left: auto;
  flex-shrink: 0;
  white-space: nowrap;
  font-size: var(--font-3xs);
  text-transform: uppercase;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--status-badge-bg, var(--bg-muted));
  color: var(--status-badge-fg, var(--text-secondary));
}
.status[data-status='running'] {
  background: var(--status-badge-bg, var(--success-muted));
  color: var(--status-badge-fg, var(--success-fg));
}
.status[data-status='starting'] {
  background: var(--status-badge-bg, var(--status-starting-muted));
  color: var(--status-badge-fg, var(--status-starting-fg));
}
.status[data-status='error'] {
  background: var(--status-badge-bg, var(--danger-deep));
  color: var(--status-badge-fg, var(--danger-fg));
}
.status[data-status='exited'] {
  background: var(--status-badge-bg, var(--bg-muted));
  color: var(--status-badge-fg, var(--text-primary));
}
.status[data-status='idle'] {
  background: var(--status-badge-bg, var(--status-idle-muted));
  color: var(--status-badge-fg, var(--status-idle-fg));
}
.status[data-status='awaiting'] {
  background: var(--status-badge-bg, color-mix(in srgb, var(--warning-fg) 20%, transparent));
  color: var(--status-badge-fg, var(--warning-fg));
}
/* 'stopped' was the one status painted in literal hex, which punched a black
 * hole through the light theme. It resolves through the palette's `ink` now,
 * like every other status. */
.status[data-status='stopped'] {
  background: var(--status-badge-bg, var(--bg-inset));
  color: var(--status-badge-fg, var(--text-bright));
  border: 1px solid var(--border-default);
}
/* A STOP the CLI did not act on: sits beside the live status badge, in the
 * warning colours, so the pane reads as still working and the press as missed.
 * A CLI launched without its bypass flag reuses the same chip. */
.stop-ineffective,
.bypass-off {
  font-size: var(--font-3xs);
  padding: 2px 8px;
  border-radius: 999px;
  white-space: nowrap;
  background: color-mix(in srgb, var(--warning-fg) 20%, transparent);
  color: var(--warning-fg);
  border: 1px dashed var(--warning-fg);
}
.xterm-host {
  flex: 1;
  min-height: 0;
  padding: 4px 8px;
  position: relative;
  transition: box-shadow 0.1s;
}
/* Agent pane: identity bar on the left, control panel on the right. */
.pane.pane-agent::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 4px;
  background: var(--agent-color);
  z-index: 3;
  pointer-events: none;
}
.pane.pane-agent .pane-header {
  padding-left: 14px;
  background: color-mix(in srgb, var(--agent-color) 10%, var(--bg-subtle));
}
.pane.pane-agent.pane-agent-awaiting {
  border-color: var(--warning-fg);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--warning-fg) 45%, transparent);
}
.agent-avatar {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--agent-color);
  color: #fff;
  font-size: var(--font-3xs);
  font-weight: 700;
}
.agent-vendor {
  min-width: 0;
  color: var(--text-secondary);
  font-size: var(--font-3xs);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.agent-sched-inline {
  flex: none;
  font-size: var(--font-3xs);
  padding: 1px 6px;
  border-radius: 99px;
  background: var(--bg-muted);
  color: var(--text-secondary);
  white-space: nowrap;
}
.agent-more-badges {
  flex: none;
  font: inherit;
  font-size: var(--font-3xs);
  line-height: 1;
  padding: 2px 6px;
  border: 1px solid var(--border-muted);
  border-radius: 99px;
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
}
/* Narrow agent pane: status > channel > schedule > other; the others fold
   behind "…" until it is opened. */
.pane.pane-agent-narrow .header-main { min-width: 0; }
.pane.pane-agent-narrow .header-main > .status,
.pane.pane-agent-narrow .header-main .exit-fault-inline,
.pane.pane-agent-narrow .header-main .stuck-inline,
.pane.pane-agent-narrow .header-main > .stop-ineffective,
.pane.pane-agent-narrow .header-main > .bypass-off { order: 1; flex: none; }
.pane.pane-agent-narrow .header-main :deep(.pane-channel) { order: 2; flex: none; }
.pane.pane-agent-narrow .header-main > .agent-sched-inline { order: 3; }
.pane.pane-agent-narrow .header-main .commander-inline,
.pane.pane-agent-narrow .header-main .muted-inline,
.pane.pane-agent-narrow .header-main .readback-toggle,
.pane.pane-agent-narrow .header-main .stale-config-inline,
.pane.pane-agent-narrow .header-main :deep(.cli-risk-inline),
.pane.pane-agent-narrow .header-main :deep(.pane-guard) { order: 4; }
.pane.pane-agent-narrow:not(.agent-badges-open) .header-main .commander-inline,
.pane.pane-agent-narrow:not(.agent-badges-open) .header-main .muted-inline,
.pane.pane-agent-narrow:not(.agent-badges-open) .header-main .readback-toggle,
.pane.pane-agent-narrow:not(.agent-badges-open) .header-main .stale-config-inline,
.pane.pane-agent-narrow:not(.agent-badges-open) .header-main :deep(.cli-risk-inline),
.pane.pane-agent-narrow:not(.agent-badges-open) .header-main :deep(.pane-guard) { display: none; }
.pane.pane-agent-narrow .header-main > .agent-more-badges { order: 5; }
.pane.pane-agent-narrow.agent-badges-open .header-main { flex-wrap: wrap; }
/* Agent panes lay these two groups out inline, exactly as before. */
.pane.pane-agent .header-hints,
.pane.pane-agent .header-actions { display: contents; }
/* CLI pane header: one layout at every width. The first row holds the name,
   status, account and controls, the view switch and the buttons on its right;
   the hint row under it shows only when it has something. What does not fit
   wraps onto the next line, so nothing is folded away or cut. Only text
   longer than a whole line ends in an ellipsis, its full text in the tooltip. */
.pane:not(.pane-agent) .header-main { min-width: 0; flex-wrap: wrap; row-gap: 3px; }
.pane:not(.pane-agent) .header-main > * { max-width: 100%; }
/* The status follows the name; only the buttons on the right are pushed over. */
.pane:not(.pane-agent) .header-main > .status { margin-left: 0; }
.pane:not(.pane-agent) .header-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}
.pane:not(.pane-agent) .header-hints {
  order: 1;
  flex-basis: 100%;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px 6px;
  min-width: 0;
}
.pane:not(.pane-agent) .header-hints > * { max-width: 100%; }
.pane:not(.pane-agent) .header-main > .loop-inline,
.pane:not(.pane-agent) .header-hints > .login-expired-inline,
.pane:not(.pane-agent) .header-hints > .switch-interrupted-inline,
.pane:not(.pane-agent) .header-hints > .account-copied-inline,
.pane:not(.pane-agent) .header-hints > .session-drift-inline,
.pane:not(.pane-agent) .header-hints > .mcp-never-connected-inline,
.pane:not(.pane-agent) .header-hints > .exit-fault-inline,
.pane:not(.pane-agent) .header-hints > .stuck-inline,
.pane:not(.pane-agent) .header-hints > .stale-config-inline,
.pane:not(.pane-agent) .header-hints > .update-available-inline,
.pane:not(.pane-agent) .header-hints > .usage-limit-inline,
.pane:not(.pane-agent) .header-hints > .usage-limit-switch {
  overflow: hidden;
  text-overflow: ellipsis;
}
/* CLI pane header and frame (0.2.57). Agent panes keep their own look.
   Chips 20px high with a 6px radius; the row's icon buttons 24px squares with
   16px line icons drawn as masks, so their text and labels stay as they are. */
.pane.pane-focus:not(.pane-agent) { border-radius: var(--radius-md); }
/* Multi-select keeps its own stronger frame. */
.pane.pane-focus:not(.pane-agent):not(.pane-selected) {
  border-color: color-mix(in srgb, var(--accent-fg) 50%, transparent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent-fg) 8%, transparent);
}
.pane:not(.pane-agent) .pane-header { padding: 8px 16px; }
.pane:not(.pane-agent) .header-main { gap: 6px; }
.pane:not(.pane-agent) .title { flex: 0 1 auto; font-size: var(--font-sm); color: var(--text-primary); }
.pane:not(.pane-agent) .header-sub { margin-top: 2px; font-size: var(--font-2xs); color: var(--text-muted); }
.pane:not(.pane-agent) .loop-btn {
  box-sizing: border-box;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 20px;
  padding: 0 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-base);
  color: var(--text-secondary);
  font-size: var(--font-2xs);
  line-height: 1;
}
/* ∞ keeps its glyph; only its frame matches the chips beside it. */
.pane:not(.pane-agent) .loop-btn { justify-content: center; min-width: 28px; padding: 0 7px; font-size: 15px; }
.pane:not(.pane-agent) .status {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 8px;
  border-radius: var(--radius-sm);
  font-size: var(--font-2xs);
  font-weight: 600;
}
/* A running pane's badge glows out softly every 1.6s; still with reduced motion. */
.pane:not(.pane-agent) .status[data-status='running'] { animation: pane-running-pulse 1.6s ease-out infinite; }
@keyframes pane-running-pulse {
  0% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--accent-fg) 35%, transparent); }
  70% { box-shadow: 0 0 0 6px color-mix(in srgb, var(--accent-fg) 0%, transparent); }
  100% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--accent-fg) 0%, transparent); }
}
@media (prefers-reduced-motion: reduce) { .pane:not(.pane-agent) .status[data-status='running'] { animation: none; } }
.pane:not(.pane-agent) .rich-toggle {
  padding: 1px;
  border-color: var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
}
.pane:not(.pane-agent) .rich-toggle button { padding: 1px 9px; border-radius: 5px; font-size: var(--font-2xs); }
.pane:not(.pane-agent) .rich-toggle button.active {
  background: var(--bg-base);
  box-shadow: 0 1px 2px color-mix(in srgb, var(--text-primary) 10%, transparent), inset 0 -2px 0 var(--brand-indigo);
  color: var(--text-primary);
  font-weight: 600;
}
.pane:not(.pane-agent) .minimize-btn,
.pane:not(.pane-agent) .rebuild-btn,
.pane:not(.pane-agent) .header-main :deep(.pch-btn) {
  width: 24px;
  height: 24px;
  border-radius: var(--radius-sm);
  font-size: 0;
}
.pane:not(.pane-agent) .minimize-btn,
.pane:not(.pane-agent) .rebuild-btn { position: static; flex: none; }
.pane:not(.pane-agent) .header-main :deep(.pch-btn) { margin: -4px 0; }
.pane:not(.pane-agent) .header-main :deep(.pane-channel) { margin-left: 2px; }
.pane:not(.pane-agent) .minimize-btn:hover,
.pane:not(.pane-agent) .rebuild-btn:hover:not(:disabled),
.pane:not(.pane-agent) .header-main :deep(.pch-btn:hover) { background: var(--bg-subtle); }
.pane:not(.pane-agent) .rebuild-btn > *,
.pane:not(.pane-agent) .header-main :deep(.pch-btn > *) { display: none; }
.pane:not(.pane-agent) .minimize-btn::before,
.pane:not(.pane-agent) .rebuild-btn::before,
.pane:not(.pane-agent) .header-main :deep(.pch-btn)::before {
  content: '';
  width: 16px;
  height: 16px;
  background: currentColor;
  -webkit-mask: var(--btn-icon) center / contain no-repeat;
  mask: var(--btn-icon) center / contain no-repeat;
}
.pane:not(.pane-agent) .header-main :deep(.pch-btn) { --btn-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M21 12a8 8 0 0 1-11.6 7.1L3 21l1.9-6.4A8 8 0 1 1 21 12z'/%3E%3C/svg%3E"); }
.pane:not(.pane-agent) .rebuild-btn { --btn-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M21 12a9 9 0 1 1-2.6-6.4'/%3E%3Cpath d='M21 3v6h-6'/%3E%3C/svg%3E"); }
.pane:not(.pane-agent) .minimize-btn { --btn-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect x='3' y='3' width='18' height='18' rx='3'/%3E%3Cpath d='M9 3v18'/%3E%3Cpath d='m16 9-3 3 3 3'/%3E%3C/svg%3E"); }
/* One keyboard focus ring for the header and its buttons. */
.pane:not(.pane-agent) .pane-header button:focus-visible,
.pane:not(.pane-agent) .pane-header [role='button']:focus-visible,
.pane:not(.pane-agent) .minimize-btn:focus-visible,
.pane:not(.pane-agent) .rebuild-btn:focus-visible,
.pane:not(.pane-agent) .header-main :deep(.pch-btn:focus-visible) {
  outline: var(--focus-ring-brand);
  outline-offset: 2px;
  box-shadow: none;
}
/* The CLI header's "⋯", last in the first row. */
.header-more {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 22px;
  padding: 0;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-base);
  color: var(--text-secondary);
  font: inherit;
  font-size: var(--font-sm);
  line-height: 1;
  cursor: pointer;
}
.header-more:hover,
.header-more[aria-expanded='true'] { background: var(--bg-subtle); color: var(--text-primary); }
/* A CLI pane narrower than HEADER_FOLD_BELOW_PX: the Formatted view's reload
   moves into "⋯". */
.pane.pane-folded :deep(.rich-reload) { display: none; }
.more-menu {
  position: fixed;
  z-index: var(--z-popover);
  display: flex;
  flex-direction: column;
  min-width: 200px;
  padding: 4px;
  background: var(--bg-overlay);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-popover);
}
.more-menu-item {
  display: flex;
  align-items: center;
  gap: 16px;
  text-align: left;
  background: none;
  border: none;
  border-radius: var(--radius-xs);
  padding: 4px 8px;
  font-size: var(--font-xs);
  color: var(--text-primary);
  white-space: nowrap;
  cursor: pointer;
}
.more-menu-item:hover:not(:disabled),
.more-menu-item:focus-visible { background: var(--bg-muted); outline: none; }
.more-menu-item:disabled { opacity: 0.5; cursor: default; }
.more-menu-text { flex: 1 1 auto; }
.more-menu-key { flex: none; color: var(--text-muted); font-size: var(--font-2xs); }
.more-menu-role { max-width: 160px; overflow: hidden; text-overflow: ellipsis; }
.xterm-host.agent-with-panel { margin-right: 200px; }
.xterm-host.agent-panel-folded { margin-right: 18px; }
.xterm-host.drag-over,
.xterm-host.cli-drag-over,
.xterm-host.plan-drag-over {
  box-shadow: inset 0 0 0 2px var(--accent-focus);
}
.xterm-host.drag-over::after,
.xterm-host.cli-drag-over::after,
.xterm-host.plan-drag-over::after {
  content: 'Drop to insert path';
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--accent-subtle);
  color: var(--accent-bright);
  font-size: var(--font-sm);
  font-family: inherit;
  pointer-events: none;
}
.xterm-host.cli-drag-over::after {
  content: 'Drop to paste this pane context';
}
/* Transient teaching hint; must never eat clicks meant for the terminal. */
.select-hint {
  position: absolute;
  right: 10px;
  bottom: 8px;
  z-index: 9;
  padding: 4px 9px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--bg-elevated) 92%, transparent);
  color: var(--text-secondary);
  font-size: var(--font-2xs);
  pointer-events: none;
}
/* Both live in the bottom-right corner; the hint steps up when the button is out. */
.select-hint.hint-raised {
  bottom: 38px;
}
/* Interruption affordance: a CLI brought back by --resume sits at its prompt
   with its transcript loaded and nothing telling it to carry on. Small,
   corner-anchored and short-lived — it retires on the first keystroke — so an
   uninterrupted pane never carries any extra chrome. */
.continue-btn {
  position: absolute;
  right: 10px;
  bottom: 8px;
  z-index: 10;
  box-sizing: border-box;
  padding: 4px 10px;
  border: 1px solid var(--accent-emphasis);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--bg-elevated) 94%, transparent);
  color: var(--accent-bright);
  font-family: inherit;
  font-size: var(--font-2xs);
  cursor: pointer;
  transition: background-color 0.15s, border-color 0.15s;
}
.continue-btn:hover {
  background: var(--accent-subtle);
  border-color: var(--accent-focus);
}
/* Formatted view: inside the input box, at the right end of the model chip's
   row (RichOutputView's .rich-meta: a 22px chip over 20px of padding). The box
   is 880px wide at most, centred, with 24px of gutter on each side. */
.continue-btn--rich {
  right: calc(max(24px, (100% - 880px) / 2) + 10px);
  bottom: 20px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  padding: 0 10px;
}
/* Change cards over the top of the terminal area; several stack and scroll.
   They never go past the bottom of the pane, where their buttons are: in a
   short one they go up over the header, down to the pane's name. */
.pane-change-requests {
  position: absolute;
  inset: 0 8px;
  z-index: 10;
  display: flex;
  flex-direction: column;
  pointer-events: none;
}
/* The header's height, given up before the cards give up any of theirs. */
.pane-change-requests::before {
  content: '';
  flex: 0 100000 var(--change-top);
  min-height: var(--change-name-bottom);
}
.pane-change-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
  max-height: max(60%, 160px);
  /* Clears the grid's layout bar (App.vue), which floats over the corner. */
  margin-bottom: 44px;
  overflow-y: auto;
  padding-top: 6px;
  pointer-events: auto;
}
/* Sits over the top of the terminal area rather than covering it: the
   scrollback stays readable and selectable while the backend is away. */
.disconnected-banner {
  position: absolute;
  left: 8px;
  right: 8px;
  top: 35px;
  z-index: 9;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 5px 10px;
  border: 1px solid var(--danger-fg);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--bg-elevated) 94%, transparent);
  color: var(--text-secondary);
  font-size: 11.5px;
  pointer-events: none;
}
.disconnected-dot {
  flex: none;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--danger-fg);
  animation: disconnected-pulse 1.6s ease-in-out infinite;
}
.disconnected-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
@keyframes disconnected-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}
@media (prefers-reduced-motion: reduce) {
  .disconnected-dot { animation: none; }
}
.prep-overlay {
  position: absolute;
  inset: 31px 0 0;
  z-index: 8;
  display: flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, var(--bg-base) 78%, transparent);
  backdrop-filter: blur(1px);
  pointer-events: auto;
}
.restoring-overlay {
  position: absolute;
  inset: 0;
  z-index: 20;
}
.prep-panel {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  max-width: min(78%, 360px);
  padding: 8px 12px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--bg-elevated) 94%, transparent);
  color: var(--text-primary);
  box-shadow: 0 8px 24px color-mix(in srgb, var(--bg-inverse) 10%, transparent);
}
.prep-spinner {
  width: 16px;
  height: 16px;
  border-radius: 999px;
  border: 2px solid var(--border-muted);
  border-top-color: var(--accent-emphasis);
  animation: prep-spin 0.8s linear infinite;
  flex: 0 0 auto;
}
.prep-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--font-xs);
  font-weight: 600;
  color: var(--text-secondary);
}
@keyframes prep-spin {
  to { transform: rotate(360deg); }
}
/* xterm.js Monaco scrollbar: show track vs thumb contrast in main buffer.
   xterm injects --vscode-scrollbarSlider-background from ITheme but the track
   has no background — add a dim track so the thumb position is distinguishable. */
/* xterm Monaco scrollbar: keep thumb (slider) always visible without a track
   background. Track stays transparent so only the thumb shows as a colored
   strip — white on dark themes, dark on light theme. Avoids the "all gray"
   appearance caused by track + thumb blending to the same shade. */
.xterm-host:not(.alt-buffer) :deep(.xterm-scrollable-element > .invisible) {
  opacity: 0.7 !important;
}
/* Alt buffer (TUI): thumb fills 100% = no useful position info. Hide it. */
.xterm-host.alt-buffer :deep(.xterm-scrollable-element > .invisible) {
  opacity: 0.08 !important;
}
</style>
