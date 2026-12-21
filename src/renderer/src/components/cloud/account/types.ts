// The shapes the account window reads from the backend, shared by
// AccountModal and the pages it is split into. They arrive as JSON, so none of
// this is checked at runtime — see the note on TrustNotice.kind.
import type { PaneGit } from '../../PaneGitChip.vue'

/** The four pages of the signed-in window, in the order the sidebar lists them. */
export const ACCOUNT_SECTIONS = ['overview', 'computers', 'phones', 'security'] as const
export type AccountSection = (typeof ACCOUNT_SECTIONS)[number]

/** Callers pass page names as plain strings (and template handlers pass their
 *  event), so only a known name is taken as one. */
export function isAccountSection(value: unknown): value is AccountSection {
  return typeof value === 'string' && (ACCOUNT_SECTIONS as readonly string[]).includes(value)
}

/** A recovery code waiting to be saved. Null on the page means there is none.
 *  `agent_widgets.recovery.pending` answers `{ code: string | null }`: a code
 *  becomes this, null becomes a null prop. Confirming sends
 *  `agent_widgets.recovery.confirm { last4 }`, which answers `{ ok }`. */
export interface RecoveryCode {
  code: string
}

/** `agent_widgets.recovery.pending`'s `elsewhere`, with `online` added from
 *  the device list: a new code waiting to be saved on another computer. */
export interface RecoveryElsewhere {
  deviceId: string
  name: string
  /** ISO time the code was made. */
  at: string
  online: boolean
}

/** `agent_widgets.summary`. `count` feeds the phones page's `widgetCount`. */
export interface AgentWidgetsSummary {
  enabled: boolean
  count: number
}

/** One step of removing a computer, as the progress dialog draws it. */
export type RemoveStepState = 'done' | 'now' | 'todo'

/** Why the server refused a removal, as the dialog shows it; '' before any. */
export type RemoveError = '' | 'wrong-password' | 'rate-limited' | 'no-password'

/** One cap from the server: how many this account has, and how many it may. */
export interface LimitPair {
  used: number
  max: number
}

/** The server's caps on this account's own computers and phones (p2p.device_limits).
 *  Either half is absent when the server did not send it; the pages then show
 *  plain counts, as they did before there were caps. */
export interface DeviceLimits {
  devices?: LimitPair
  phones?: LimitPair
}

export interface LinkStatus {
  state:
    | 'unconfigured'
    | 'connecting'
    | 'waiting-for-keychain'
    | 'connected'
    | 'unreachable'
    | 'unauthorized'
  serverUrl: string
  hasToken: boolean
  detail: string
  deviceId: string
  accountEmail?: string
  displayName?: string
  /** Soft gate: an unverified account works normally, it is only flagged. */
  emailVerified?: boolean
  /** Why the last dial failed, verbatim from the socket. Shown rather than
   *  paraphrased: "not connected" is the part the user already knows. */
  lastError?: string
  /** Seconds until the next dial, or null where waiting is not the answer. */
  nextRetryInS?: number | null
  /** This machine's own signing key, as the short digest people compare.
   *  Read straight from the local key — it never goes near the server. */
  selfFingerprint?: string
  /**
   * The user turned this link off. Reported beside `state`, never folded into
   * it: pausing is something a person did, and showing it as "unreachable"
   * would blame the network for their own switch.
   */
  paused?: boolean
  /** Signed out without the server hearing it: this machine still has to be
   *  removed from the account on another computer. */
  logoutPending?: { deviceName: string; at: string } | null
}

/**
 * Something about a peer's identity that the user has to be told.
 *
 * Three kinds, and the difference between the first two is the whole point:
 * meeting a device for the first time is a statement, while a device whose key
 * changed is a refusal in progress — and a key change looks exactly like an
 * impersonation attempt, because in the data they are the same event.
 */
export interface TrustNotice {
  key: string
  /** Every kind trust_store can record — kept in step with its
   *  ALL_NOTICE_KINDS by a test, because nothing else can. A missing member is
   *  legal TypeScript (these values arrive as JSON), and the cost is not a
   *  render failure: the notice falls through to the last branch below and is
   *  announced as something it is not. */
  kind:
    | 'device-first-seen'
    | 'device-key-changed'
    | 'device-pairing'
    | 'remote-command'
    | 'policy-unverified'
    | 'member-changed'
    | 'plaintext-refused'
  deviceId: string
  at: number
  memberId?: string
  /** first-seen */
  fingerprint?: string
  /** device-pairing: paired | refused | revoked */
  pairing?: string
  /** device-pairing: sig2-refused-clock-ahead | sig2-refused-clock-behind */
  minutes?: number
  /** device-pairing, remote-command */
  deviceName?: string
  /** remote-command */
  workspace?: string
  paneName?: string
  /** first-seen: this device landed in the "my own machines" ring. */
  own?: boolean
  /** key-changed: both halves, so a person can compare them out of band. */
  pinnedFingerprint?: string
  offeredFingerprint?: string
  /** policy-unverified, member-changed */
  reason?: string
  /** plaintext-refused: which message was dropped. */
  msgKey?: string
  seq?: number
  expected?: number
}

/** One CLI pane, as Navide-Server's session directory describes it. */
export interface NetworkPane {
  sessionId: string
  paneId: string
  agentKey: string
  title: string
  workspace: string
  workspacePath: string
  /** running | waiting | exited | disconnected | not-opened — or anything a newer server invents. */
  status: string
  hostOnline: boolean
  /** When the session started, ISO-8601, or '' when the directory did not say.
   *  The backend has always sent it; nothing read it, so every row was silent
   *  about age. It is a start time and is labelled as one — the roster carries
   *  no last-activity stamp, and printing one would be a claim we cannot make. */
  startedAt?: string
  /** This machine's own panes only, and only inside a git checkout: the
   *  backend reads it locally and never uploads it. */
  git?: PaneGit
  /** An embedded AI panel's window ('pm', 'plans', 'git', 'editor'); absent
   *  for a window pane, and from a backend or peer that does not send it. */
  surface?: string
}

export interface NetworkDevice {
  /** Set for a machine reached through an organization grant. */
  org?: OrgLabel
  /** self | trusted | pending | blocked | revoked — where this device stands with this
   *  machine. The list said nothing about it, so an unvouched device looked
   *  exactly like a vouched one while the card above asked you to confirm it. */
  trustState?: string
  deviceId: string
  deviceName: string
  isLocal: boolean
  online: boolean
  paneCount: number
  panes: NetworkPane[]
  /** This row can be paired from here, without waiting for that machine to send
   *  anything: it is undecided, the directory advertises a key to pin, and that
   *  key is attributed to this account. */
  canTrust?: boolean
  /** The newest thing the directory says about this machine. Shown on an
   *  offline row so "offline" reads as "not right now" rather than "gone". */
  lastSeenAt?: string
  /** The digest of the key that would be pinned — the one part of a pairing a
   *  server cannot fake, so it is what the confirmation below asks about.
   *  Empty on every row where there is nothing to decide. */
  signFingerprint?: string
}

/**
 * One pairing exchange, waiting on a person at this end or the other.
 *
 * Both machines derive the same six digits from both signing keys and both
 * nonces, and a person at each end confirms they match. Neither is pinned until
 * both have — which is the whole difference from the button this replaced,
 * where one side decided and the other found out when something ran.
 */
export interface Pairing {
  deviceId: string
  deviceName: string
  /** initiator | responder — which sentence to show, nothing more. */
  role: string
  /** awaiting-response | awaiting-local | awaiting-remote */
  state: string
  /** The six digits, as "482 913". Empty until both nonces are known. */
  code: string
  /** Their signing key's digest, beside the code so the two things a person can
   *  compare are in the same place. */
  fingerprint: string
  /** When it stops waiting, in seconds since the epoch. */
  expiresAt?: number
  /** Set only for another organization's machine. */
  org?: OrgLabel
}

/** Which organization a machine belongs to, and whose it is. */
export interface OrgLabel {
  grantId: string
  orgName: string
  ownerName: string
  /** A member of your own organization rather than of a linked one. */
  sameOrg?: boolean
}

/** A device that tried to reach a pane here and was refused. */
export interface AccessRequest {
  key: string
  memberId: string
  deviceId: string
  deviceName: string
  workspace: string
  paneName: string
  attempts: number
  /** Set only when the knock came from another organization's machine. */
  org?: OrgLabel
}

/** A device or member refused ahead of every rule. */
export interface BlockedEntry {
  deviceId: string
  memberId: string
  deviceName: string
  reason: string
}

/**
 * A device this machine pinned but nobody has vouched for yet.
 *
 * Deliberately not a notice. A notice records that something happened and can
 * be acknowledged away; this records a question that is still open, and
 * dismissing the first-sighting notice must not be able to answer it.
 *
 * Every row here is a machine that actually tried to reach this one. The card
 * briefly also listed every device the directory advertised, which put a
 * question on it that no answer could clear: the row was rebuilt from the
 * directory on the next poll, so unpairing dropped the pin and grew the row
 * straight back. Pairing a machine that has never messaged this one moved to
 * the quiet button on its row in the network list.
 */
export interface PendingDevice {
  deviceId: string
  /** What the directory calls this machine. Absent for a device the directory
   *  has not mentioned, which is the only case the id has to stand in for. */
  deviceName?: string
  online?: boolean
  paneCount?: number
  workspaces?: string[]
  memberId?: string
  at?: number
  fingerprint?: string
}

export interface NetworkSnapshot {
  state: LinkStatus['state']
  deviceId: string
  devices: NetworkDevice[]
  /** Absent on a backend that predates the trust surface. */
  accessRequests?: AccessRequest[]
  blocked?: BlockedEntry[]
  trustNotices?: TrustNotice[]
  /** Absent on a backend that predates first-sight approval. */
  trustPending?: PendingDevice[]
  /**
   * Non-empty means this machine has lost the trust state it once had, and all
   * cross-device traffic is stopped in both directions until it is understood.
   * There is deliberately no button to clear it: starting over is exactly what
   * an attacker who deleted that state wants next.
   */
  trustLocked?: string
  /** "full" when that stop is a trust record with no room left: intact, and
   *  unpairing a device is the way back, so there is no start-over to offer. */
  trustLockedCode?: string
  /** No rules written under this identity yet, so nothing inbound is accepted.
   *  Reachable by recovering — a machine that heals a device conflict lands on
   *  a new identity with an empty policy. */
  policyEmpty?: boolean
  /** True when that stop is a read that may succeed next time — the offer to
   *  erase everything waits on this being false. */
  trustLockedTransient?: boolean
  /** The record is there but cut off — a damaged record is known to be
   *  useless, so the card says so and that pairing again is the fix. */
  trustDamaged?: boolean
  /** The trust journal (notices, delivered-message ledger) is unreadable or
   *  was set aside; the backend's sentence says which. Pairing is unaffected. */
  trustJournalProblem?: string
}
