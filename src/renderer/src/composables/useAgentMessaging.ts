import { readonly, ref, shallowRef } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import {
  renderEnvelope,
  renderSpawnKickoff,
  renderFailureNotice,
  renderStaleNotice,
  renderUnsureNotice,
  reasonToEnglish,
  holdToEnglish,
  defaultMessagingName,
  isChannelTarget,
  isQualifiedTarget,
  normalizeMessagingName,
  uniqueMessagingName,
  PUSH_UNCLEAR_LIMIT,
  INJECT_TIMEOUT_RETRY_LIMIT,
} from '../lib/agentMessaging'
import { normalizeForMatch, TAIL_MATCH_LEN } from '../lib/injectEcho'

/**
 * Inter-CLI messaging: pane name registry + per-target delivery queue.
 *
 * Singleton module-level state (same pattern as useNotify). App.vue configures
 * the runtime deps (deliver/isPaneIdle) once at mount via configureMessaging();
 * unit tests inject fakes and call _resetMessagingForTest().
 *
 * Delivery discipline: one in-flight injection per target pane, only when the
 * pane is idle, FIFO per target. No count or rate cap: every message waits its
 * turn. Loop guards: a two-pane ping-pong detector (see checkLoop) and the
 * global pause switch. A message that has not been taken
 * off its queue yet can still be withdrawn — see cancelMessage().
 */

export type MessageStatus = 'queued' | 'delivering' | 'delivered' | 'failed' | 'cancelled'

/**
 * Why a message is still sitting in `queued`. `key` is an i18n key suffix the
 * log panel renders as `msg.hold-<key>`; `n` is its only parameter (the number
 * of messages ahead of this one). Transient by design — it describes a live
 * gate, so it is never persisted and never restored.
 */
export interface MessageHold {
  key: string
  n?: number
  /** The whole queue's length, sent to the backend for a user-lane message
   *  only (its chat is told when the queue is long). Never stored on a row. */
  queued?: number
}

/**
 * Why a message failed. `key` is an i18n key suffix the log panel renders as
 * `msg.reason-<key>`, with `params` as its substitutions.
 *
 * `raw` is the escape hatch for text this app did not author — an exception
 * message, or an error from a backend old enough not to send a code — and
 * renders the text verbatim.
 */
export interface MessageReason {
  key: string
  params?: Record<string, string | number>
}

export function rawReason(text: string): MessageReason {
  return { key: 'raw', params: { text } }
}

/** Reasons cross a process boundary twice — the log store and the delivery
 *  report to another window — and both carry text, so they travel as JSON. */
export function encodeReason(reason: MessageReason): string {
  return JSON.stringify(reason)
}

/** The inverse, and the compatibility path: a row written before reasons were
 *  structured holds a plain English sentence, which decodes to `raw`. */
export function decodeReason(encoded: string | undefined | null): MessageReason | undefined {
  if (!encoded) return undefined
  try {
    const parsed = JSON.parse(encoded)
    if (parsed && typeof parsed === 'object' && typeof parsed.key === 'string') {
      return parsed as MessageReason
    }
  } catch {
    /* not JSON — a pre-structured reason, handled below */
  }
  return rawReason(encoded)
}

export interface AgentMessage {
  id: number
  /** Persistence key, `${bootUid}:${id}`. `id` is a module counter that restarts
   *  at 0 on every reload and is shared-by-value across windows, so only this is
   *  safe as a key in the (global) backend store. */
  uid: string
  from: string
  to: string
  /** Which CLI vendor each side is (an `agentKey`), captured when the message
   *  was sent. Snapshotted rather than looked up on render: a pane can be
   *  renamed, closed, or rebuilt onto a different CLI, and the log has to keep
   *  showing who actually took part. Absent for a sender outside any pane (an
   *  external MCP client) and for rows restored from before this was stored. */
  fromAgent?: string
  toAgent?: string
  /** Raw (unsanitized) content, for display in the log panel. */
  content: string
  status: MessageStatus
  /** 'notice' marks a message Navide wrote itself (delivery-failure feedback to
   *  a sending pane) rather than one an agent sent. It stops a bounced notice
   *  from producing another one, and it is what the log panel reads to suppress
   *  Resend — so unlike `hold` it is persisted: after a reload the panel must
   *  still know what a row is without parsing its text.
   *
   *  'ack' marks a message that is logged and never delivered: a bare
   *  acknowledgement ("got it", "done") the user may want to read in the log,
   *  but that must not interrupt the recipient. It is the only kind that never
   *  enters a queue, so nothing is ever typed into the recipient's pane. */
  kind?: 'notice' | 'fallback' | 'ack'
  /** Failure reason when status === 'failed'. */
  reason?: MessageReason
  /** Why this message has not been injected yet, while status === 'queued'. */
  hold?: MessageHold
  /** Its pane waits for the user's pick of a conversation; stored as HELD_FOR_CHOICE. */
  heldForChoice?: boolean
  /** Set once the sender has been told this message is still held, so it is
   *  told once and not every second. In-memory only, like `hold`: a restored
   *  row is not queued any more and has nothing left to warn about. */
  staleNotified?: true
  /** Set on a message that reached its pane without being typed in: `hook` for
   *  a claude Stop hook that was handed it as its next instruction, `read` for
   *  a recipient that asked for it itself (the `cli_read_incoming` MCP tool),
   *  `push:<kind>` for one of the vendor push channels. Like `hold` it is
   *  in-memory only: it describes how a live row got out, and a restored log has
   *  no delivery left to explain.
   *
   *  'ack' is the odd one out: it records that the message deliberately never
   *  went out at all. The row is settled and correct — an 'ack' kind is only
   *  ever logged — so this says how it was settled, not how it was typed in.
   *  'channel' is a reply to a chat sender, left for the backend to post. */
  route?: 'hook' | 'read' | 'ack' | 'channel' | `push:${string}`
  /** Set when the receiving panel typed the message in after giving up waiting
   *  for its CLI to go quiet (the 'delivered-while-busy' delivery reason): it
   *  arrived, but mid-turn. In-memory only, like `route`. */
  deliveredWhileBusy?: true
  /** `uid` of the message this one answers, set when the sender echoed back the
   *  correlation id carried in that message's envelope. Persisted (`reply_to`):
   *  a recipient reading its own mail over MCP has to be able to see what a
   *  message answers, and unlike `hold` the link does not stop being true when
   *  the row stops being live. */
  inReplyTo?: string
  /** The routing key both ends of this message know it by — `<paneId>:<seq>` for
   *  a window-to-window send, `<paneId>:mcp:<hex>` for one from `cli_send`. It
   *  is the correlation id the envelope hands out, so it is also what a reply
   *  echoes back in `re:`.
   *
   *  Absent for a message between two panes of THIS window: nothing routes it,
   *  so no such key is ever minted, and both ends already share this row. Never
   *  invent one — the whole value of the field is that the sender's `msg_key`
   *  and the recipient's copy are the same string. */
  correlationId?: string
  createdAt: number
  deliveredAt?: number
  /** Set when the message crossed a workspace boundary. 'outbound' entries live
   *  in the sending window and are resolved by a delivery report; 'inbound'
   *  entries live in the receiving window and are delivered locally. */
  remote?: 'outbound' | 'inbound'
  /** The other workspace involved, for display in the log panel. */
  remoteWorkspace?: string
  /** An 'inbound' row the backend routed between two panes of the same
   *  workspace (an MCP cli_send, say): it keeps the inbound delivery rules but
   *  did not cross a workspace boundary, so the log shows no cross-workspace
   *  badge for it. */
  sameWorkspace?: boolean
  /** An inbound row's sender when that pane is in this window too, by its
   *  handle here (`from` is the qualified address): this window then holds no
   *  outbound row, so the sender hears of a failure from this one. */
  localSender?: string
  /** How a routed message's envelope was fenced: `routed` plus `external` and
   *  `no-reply-route` as they applied; `opening` on a pane's first task that
   *  had to wait. Persisted (`envelope_flags`) so a row
   *  revived after an App restart gets the same envelope; see requeueRestored. */
  envelopeFlags?: string
  /** The person's own words (they came with a receipt), not just anyone's in a chat. In-memory only. */
  own?: true
  /** The pane that sent it, where one did: its name can change, and is written in more than one way. In-memory only. */
  fromPaneId?: string
}

/** A log row as the backend store holds it (snake_case DB columns; `from`/`to`
 *  are reserved-ish words in SQL, hence `sender`/`recipient`). */
export interface PersistedMessageRow {
  uid: string
  created_at: number
  status: MessageStatus
  sender: string
  recipient: string
  content: string
  /** JSON-encoded MessageReason; see encodeReason(). */
  reason?: string
  delivered_at?: number
  remote?: 'outbound' | 'inbound'
  remote_workspace?: string
  sender_agent?: string
  recipient_agent?: string
  /** See AgentMessage.kind. Absent on rows written before the column existed,
   *  which is exactly right — every one of them is an ordinary message. */
  kind?: 'notice' | 'fallback' | 'ack'
  /** See AgentMessage.inReplyTo — the `uid` of the row this one answers. */
  reply_to?: string
  /** See AgentMessage.correlationId. */
  correlation_id?: string
  /** The workspace of the pane the row was addressed to, stamped by the backend
   *  when the row was first written (agent_msg.log_append). Read only to tell
   *  which restored rows belong to this window's panes; see hydrateLog(). */
  recipient_workspace?: string
  /** See AgentMessage.envelopeFlags. */
  envelope_flags?: string
}

/** A status patch for an already-persisted row. */
export interface PersistedMessageUpdate {
  uid: string
  status?: MessageStatus
  /** JSON-encoded MessageReason; see encodeReason(). */
  reason?: string
  delivered_at?: number
}

/**
 * How a push attempt ended.
 *
 * The distinction that matters is the last one. Some channels write the CLI's
 * composer, and a failure after that write leaves the envelope sitting in it:
 * typing the same message in on top would submit it twice over, concatenated.
 * So an 'unclear' push is not retried in the same breath — the message goes
 * back to the head of its queue and the next pump decides again, by which time
 * the pane has either sent what it was holding or been cleared.
 *
 * - `landed`   — the CLI took it; nothing further to do.
 * - `declined` — the channel did not take it and touched nothing. Safe to type
 *                the message in right away.
 * - `unclear`  — the channel may be holding the text. Re-queue, never type.
 * - `lost`     — no answer came back, so the CLI may have taken it. Re-queue,
 *                never type; the next pump asks again under the same push id
 *                (see PUSH_LOST_WINDOW_MS).
 */
export type PushOutcome = 'landed' | 'declined' | 'unclear' | 'lost'

/** How long after a push's first attempt the backend can still be asked how
 *  it went. The backend keeps an outcome 120 s after the push settles, and a
 *  push never settles before its first attempt starts; the margin covers a
 *  pump that runs late. Past it, a push asked again might go out twice, so the
 *  message is marked possibly delivered instead. */
export const PUSH_LOST_WINDOW_MS = 100_000

export interface RouteResult {
  ok: boolean
  /** The backend's English sentence, kept as the fallback when it sends no
   *  code (an older backend). */
  error?: string
  /** Machine code for the same failure, resolved against `msg.reason-*`. */
  errorCode?: string
  errorParams?: Record<string, string | number>
  targetDisplay?: string
  targetWorkspacePath?: string
  /** The resolved target's CLI vendor, which only the backend registry knows
   *  for a pane in another window. */
  targetAgentKey?: string
}

export interface MessagingDeps {
  now: () => number
  /** How long after the restore the queued messages of a pane that registers
   *  again are put back on its queue. Absent → REVIVE_WINDOW_MS. An update
   *  restart brings every pane back one batch at a time, which can take longer. */
  reviveWindowMs?: () => number | undefined
  /** Whether this window alone runs the panes of that workspace, so that a
   *  restored message nothing here claimed is known to be lost. */
  ownsWorkspace?: (path: string) => boolean
  /** Whether a CLI runs behind the pane (false for a restore placeholder). */
  isPaneOpen?: (paneId: string) => boolean
  /** Inject text into a pane; resolves true when the injection verified OK.
   *  `shouldAbort` turns true when the user withdraws the message while the
   *  pane's PTY is holding it unread (see cancelMessage); an injection that
   *  honours it clears what it wrote and resolves false. */
  /** true: typed. false: did not arrive. null: put it back at the head of the
   *  queue, nothing spent. `{ failed }`: refused for good, with the reason the
   *  sender is told (a terminal command the backend will not type).
   *  `{ unconfirmed }`: typed and submitted, but the CLI has not shown it
   *  received it — see UNCONFIRMED_REASON. `{ timedOut }`: the backend did
   *  not answer the write in time; nothing is left in the box, so the queue
   *  may try again (INJECT_TIMEOUT_RETRY_LIMIT). */
  /** `prefill`: a plain terminal message sent with cli_send submit: false —
   *  typed onto the command line without Enter, for the user to run. */
  /** `fromAgent`: another pane sent it (see agentHoldKey). */
  deliver: (paneId: string, text: string, shouldAbort?: () => boolean, prefill?: boolean, fromAgent?: boolean) =>
    Promise<boolean | null | { failed: MessageReason } | { unconfirmed: true } | { timedOut: true }>
  /** True when the pane can accept an injection right now (idle + settled). */
  isPaneIdle: (paneId: string) => boolean
  /** Why isPaneIdle() said no, as an i18n key suffix under `msg.hold-*`. Must
   *  be derived from the same gate as isPaneIdle so the log cannot claim a
   *  reason the gate does not actually apply. Absent → a generic 'busy'. */
  idleHoldKey?: (paneId: string) => string | null
  /** What holds only the messages another pane sent, by the same kind of key: the
   *  user's own go in ahead of them. */
  agentHoldKey?: (paneId: string) => string | null
  /** True when the pane's CLI has ended and the pane is left on screen
   *  (exited). Nothing will be typed into it again until someone rebuilds it,
   *  which moves the queue first (handOverQueue), so what is queued for it
   *  fails as 'pane-exited' and each sender is told. A restore placeholder is
   *  not exited: its queue waits for it to be opened. */
  paneExited?: (paneId: string) => boolean
  /** Whether the user said no to the folder this pane was to start in. What is
   *  queued for it fails with that reason instead. */
  startDeclined?: (paneId: string) => boolean
  /** Told on every handOverQueue(), queued messages or not: the pane under
   *  `fromId` is now `toId`, for what the window keys on the pane id. */
  onQueueHandOver?: (fromId: string, toId: string) => void
  /** A person's message from a phone or a chat (the user lane) is in the pane,
   *  typed or pushed; `startedAt` is when its delivery began. */
  personDelivered?: (paneId: string, startedAt: number) => void
  /** A pane's first task that had to wait is in now; `from` opened the pane. */
  openingDelivered?: (paneId: string, from: string) => void
  /** A pane's first task that had to wait, and that no pane gave, was never typed
   *  and never will be: its pane closed or its CLI exited, or it
   *  `moved` to another window, which does not take it up. `name` is the pane's.
   *  True when the user was told. */
  openingLost?: (paneId: string, name: string, moved: boolean) => boolean
  /** Why the head message must not be typed into this pane at all, checked
   *  once the gate is open (so it sees the pane as it will be typed into), or
   *  null. A refusal fails the message instead of holding it — waiting would
   *  not change the answer. Today: a multi-line command for a plain terminal
   *  whose shell has no bracketed paste. */
  refuseDelivery?: (paneId: string, envelope: string) => MessageReason | null
  /** True while a STOP a person pressed still holds this pane's queue until
   *  they type (see messagingGateStatus). The typed and push paths see it
   *  through isPaneIdle/pushTarget; drainForHook skips those, so it asks this. */
  stopHeld?: (paneId: string) => boolean
  /** When the pane's last turn ended (0: never): `seen` and `stopped` (interrupted) by this window's
   *  clock, `logged` by the CLI's log. Absent or null (Guard off): nothing waits for it. */
  turnEnds?: (paneId: string) => { seen: number; logged: number; stopped: number } | null
  /** The push channel that could take a message for this pane right now, or
   *  null when there is none — the vendor has no channel, it is not armed, or
   *  the gates that channel still answers to are closed. Non-null is what lets
   *  a message skip isPaneIdle(), so the caller must have applied whichever
   *  gates that channel does keep. */
  pushTarget?: (paneId: string) => { kind: string } | null
  /** Hand the envelope to that channel. See {@link PushOutcome} — anything but
   *  'landed' ends in the typed path, immediately or on a later tick. */
  pushDeliver?: (paneId: string, text: string, pushId: string) => Promise<PushOutcome>
  /** Ask the backend registry to route a target this window does not own.
   *  Absent (or throwing) → cross-workspace addressing degrades to the previous
   *  local-only behaviour. */
  routeRemote?: (args: {
    fromPaneId: string
    fromName: string
    to: string
    content: string
    msgKey: string
    /** Correlation id this message is answering, echoed back to the window that
     *  handed it out. Absent for a message that starts a thread. */
    replyTo?: string
    /** SendOptions.openTarget: the window holding the target opens it if it is a
     *  restore placeholder. */
    openTarget?: boolean
    evenIfRunning?: boolean
  }) => Promise<RouteResult>
  /** Open a restore placeholder a message was just queued for (SendOptions.openTarget).
   *  Called for any target; a pane that is not a placeholder is left alone. */
  openPlaceholder?: (paneId: string, evenIfRunning?: boolean) => void
  /** A pane's message was queued for another pane of this window, so nothing in
   *  the backend saw it (a routed one it does): it keeps who waits for whom.
   *  Not called for an ack or for Navide's own notices. */
  noteSentLocally?: (fromPaneId: string, toPaneId: string) => void
  /** Tell the sending window how an inbound cross-workspace message ended.
   *  The caller serializes; see encodeReason(). */
  reportDelivery?: (msgKey: string, ok: boolean, reason: MessageReason | null) => void
  /** Ask what became of an outbound message nobody has reported on. The answer
   *  comes back through resolveRemoteDelivery, or not at all while the message
   *  still waits. No window took it before `sentAt`. */
  askDelivery?: (msgKey: string, sentAt: number) => void
  /** Ask the window that owns the target's queue to drop a message this window
   *  sent. The answer comes back over the ordinary delivery-report path, so a
   *  window that is gone (or a message already on its way in) simply leaves the
   *  row as it was. Rejecting means the request never left this machine. */
  requestRemoteCancel?: (msgKey: string) => Promise<unknown> | void
  /** Tell the backend why a tracked message has not gone out yet, so an MCP
   *  caller can read the hold this panel shows. Called only when a message's
   *  hold KEY changes — never on the per-second re-annotation. */
  reportHold?: (msgKey: string, hold: MessageHold | null) => void
  /** Name, in one go, every message of others that still waits here. */
  reportStillHeld?: (msgKeys: string[]) => void
  /** Name the messages of others a reload left waiting for their pane to come
   *  back, and how much longer one that does is given them. */
  reportRestored?: (msgKeys: string[], forMs: number) => void
  /** Tell the backend a message from another pane of this window ('': from Navide) now waits for `paneId`. */
  reportQueued?: (paneId: string, fromPaneId: string) => void
  /** Tell the user two panes were caught answering each other in a loop and
   *  messages between them are paused. Called once per pause. */
  notifyLoopPaused?: (a: string, b: string, minutes: number) => void
  /** Mirror the log into the backend store. All three are optional — without
   *  them the log stays in-memory only, exactly as it was before. The caller
   *  batches; these are called once per row/transition. */
  persistAppend?: (rows: PersistedMessageRow[]) => void
  persistUpdate?: (updates: PersistedMessageUpdate[]) => void
  persistClear?: (keepStatuses: MessageStatus[]) => void
}

/**
 * Ping-pong loop guard. There is no per-pair rate and no queue cap: a commander
 * handing out twenty tasks in a minute, or ten panes reporting to one at once,
 * is normal traffic and every message waits its turn. What still has to stop is
 * two agents answering each other forever, so the guard looks for that shape
 * and nothing else: messages that ALTERNATE between the same two panes, each
 * one repeating (see LOOP_SIMILARITY) what its own side said last time.
 *
 * LOOP_ECHO_THRESHOLD such echoes in a row pause the pair — three full round
 * trips of the same exchange after it was first said, which an agent doing
 * real work does not produce (each new task or report differs). Only repeated
 * content is refused while paused; a message with something new in it ends the
 * pause, and the pause also lapses after LOOP_PAUSE_MS on its own.
 */
export const LOOP_ECHO_THRESHOLD = 6
export const LOOP_WINDOW_MS = 10 * 60_000
export const LOOP_PAUSE_MS = 10 * 60_000
/** Jaccard similarity of two messages' word sets (CJK counted per character)
 *  at or above which one counts as repeating the other. High enough that a new
 *  task never matches the last one ("Task 3: …" and "Task 4: …" differ), low
 *  enough that a line reworded by a word or two still does. */
export const LOOP_SIMILARITY = 0.8
/** Turns remembered per pair; the detector only ever looks a few back. */
const LOOP_HISTORY = 8
/**
 * Queue depth at which a sender is told the target is backed up. Not a cap —
 * the message is queued like any other. A pane takes one message per turn, so
 * the twentieth in line waits twenty turns, typically far longer than the
 * two-minute STALE_HOLD_MS a sender would otherwise wait to hear about it;
 * telling the sender at once lets it decide to wait, reroute or tell the user.
 * One notice per sender per backlog: it is reset once the queue drops below.
 */
export const BACKLOG_NOTICE_AT = 20
/**
 * Settled rows kept in the in-memory log. A row still queued or delivering is
 * never evicted — the queue has no cap, and evicting a waiting row would drop
 * its message (see capLog). Every row is also written to the backend store on
 * append, so memory holds only what the panel shows plus the waiting texts.
 */
const LOG_CAP = 500
/** How long an outbound cross-workspace message goes without a report before
 *  the backend is asked about it, and between two such questions. A pane may be
 *  busy or unopened for hours, so silence alone never fails a message: the
 *  backend answers only once no window has it. Longer than the five minutes it
 *  keeps messages for a window that is away (window_queue PARK_S). */
const REMOTE_ACK_TIMEOUT_MS = 10 * 60_000
/** From this age on the backend is asked every minute, and a message whose pane
 *  has gone fails. One sent to another device fails at this age regardless. */
const REMOTE_LATE_MS = 30 * 60_000
/** How often a window says it still holds the messages others sent it. */
const STILL_HELD_EVERY_MS = 10 * 60_000
/** How long a correlation id handed out in an envelope stays linkable: long
 *  enough for a slow turn to answer, short enough that the table cannot grow
 *  for the life of the session. */
const CORRELATION_TTL_MS = 30 * 60_000
/** How long a message may stay queued before its sender is told it is stuck.
 *  Matches the backend's _STALE_HOLD_S, which answers the same question for an
 *  MCP caller (cli_check_message's `stale`). The two clocks start a round trip
 *  apart — the row is created here, the backend entry when the send reaches it —
 *  and nothing compares them, so they need to agree on the threshold and not on
 *  the moment. */
export const STALE_HOLD_MS = 120_000
/**
 * How long a reserveIncoming() reservation may stay open before the queue takes
 * its message back.
 *
 * This is not a guard against losing a message — the two-phase protocol already
 * covers that, since an unsettled row never leaves its queue. It guards against
 * the pane going permanently DEAF: a reserved head stops pumpPane() and
 * drainForHook() from touching that queue, so a reservation that is never
 * settled would silently end delivery to that pane for the life of the window,
 * with no error and nothing in the UI to show for it. Nothing else expires it —
 * expireStaleRemotes() only covers OUTBOUND messages awaiting another window's
 * report.
 *
 * Sized off the RPC that settles it: `ui.invoke` gives an ordinary action 15s
 * (the backend's `_UI_INVOKE_TIMEOUT_S`), so double that leaves an answer that
 * is merely slow room to arrive. The trade-off runs both ways and neither side
 * is free — expire too late and the pane stays deaf for longer; expire too
 * early and a settle still in flight loses its race against the next pump,
 * which would hand the same message over twice.
 */
export const READ_RESERVE_TIMEOUT_MS = 30_000


/** A plain shell pane's agentKey. A message to one is typed in verbatim and
 *  run as a command line, so it gets no envelope, no reply hint and no
 *  correlation id — every extra line would be executed by the shell. */
export const TERMINAL_AGENT_KEY = 'terminal'
/** How long {@link awaitingReply} keeps a pane from the automatic reclaims. */
export const AWAITING_REPLY_MS = 30 * 60_000
/** Navide's own text (a delivery-failure notice, a fallback report) is prose
 *  for an agent to read; typed into a shell it would run as a command. */
const TERMINAL_NOTICE_REASON = rawReason('a Navide notice is never typed into a plain terminal pane — the shell would run it')
/** Content from outside this machine's user (a chat channel, a remote device)
 *  would run as the user's own shell command in a terminal. */
/** A command held that long is no longer the one the sender meant to run now:
 *  typing it once the shell frees up, perhaps hours later, would surprise the
 *  user at the keyboard — so it fails and the sender decides again. */
const TERMINAL_STALE_REASON = rawReason('not typed: the terminal stayed busy for 2 minutes — a held command is never run late; resend it if it still applies')
const TERMINAL_EXTERNAL_REASON = rawReason('external content is never typed into a plain terminal pane — the shell would run it')

/** Handle Navide writes its own messages under — delivery-failure notices here,
 *  SPAWN feedback in App.vue. Reserved rather than merely unregistered: a pane
 *  answering to it would be mistaken for Navide by the loop guard, and paneIdOf()
 *  would hand Navide's own notices to that pane instead of failing. */
export const NOTICE_SENDER = 'Navide'
/** Verdict for an outbound message the receiving window never answered for.
 *  See expireStaleRemotes(). */
const NO_REPORT_REASON: MessageReason = { key: 'no-report' }

/** Reserved `to:` keywords that fan a message out to every other pane instead
 *  of a single named target. `all` (case-insensitive) or `*`. */
export function isBroadcastTarget(to: string): boolean {
  const t = to.trim().toLowerCase()
  return t === 'all' || t === '*'
}

/** Verdict for a message whose target pane's CLI has exited. See
 *  failExitedPaneQueues(). */
const PANE_EXITED_REASON: MessageReason = { key: 'pane-exited' }
const START_DECLINED_REASON: MessageReason = { key: 'folder-start-declined' }
/** Reason written onto rows that were still in flight when the window died. */
const HYDRATE_LOST_REASON: MessageReason = { key: 'window-reloaded' }
/** On a row held for the user's pick for longer than REVIVE_CHOICE_MAX_AGE_MS. */
const CHOICE_EXPIRED_REASON: MessageReason = { key: 'choice-expired' }
/** Stored on a queued row while `heldForChoice`, never shown. */
const HELD_FOR_CHOICE = 'session-choice'
/** How old a row the previous window left queued may be and still be revived.
 *  A restart takes minutes; a row older than this was abandoned long ago, and
 *  typing it in now would only surprise its recipient. */
const REVIVE_MAX_AGE_MS = 6 * 3_600_000
/** The same for a row that was held for the user's pick when the window went. */
const REVIVE_CHOICE_MAX_AGE_MS = 3 * 24 * 3_600_000
/** How long after the snapshot arrives a restored pane may still claim its
 *  rows. Restore registers its panes right away; a pane registering later is a
 *  project moved over from another window, which may have revived them itself. */
const REVIVE_WINDOW_MS = 10 * 60_000
/** Verdict reported back for a message the sender withdrew. Travels the same
 *  reportDelivery path as a failure, and the sending window reads the key to
 *  land its own row on `cancelled` rather than `failed`. */
const CANCELLED_REASON: MessageReason = { key: 'cancelled' }
/** Reason on a message that was typed and submitted into a CLI that never
 *  showed it received it (a just-resumed one; see App's deliverAgentMessage).
 *  The row reads `delivered` with this caveat rather than `failed`: it may well
 *  be running, and a failure invites the resend that would run it twice. Sent
 *  back with ok=false so the backend can tell it apart, and followed by an ok
 *  report if the transcript shows the message later (confirmDelivery). */
const UNCONFIRMED_REASON: MessageReason = { key: 'delivery-unconfirmed' }
/** Why a row of logKeptReply was not sent, by what is known of it. `kept` is
 *  stored with the row: withdrawKeptReplies knows it by that. */
const KEPT_BACK_REASONS: Record<'not-sent' | 'unconfirmed', MessageReason> = {
  'not-sent': { key: 'delivery-failed', params: { kept: 1 } },
  unconfirmed: { key: 'delivery-failed', params: { kept: 1 } },
}
/** The same, reported to a sender in another window for a message its target's
 *  CLI ended on. An ordinary unconfirmed one has most likely arrived and says
 *  nothing; this one may well not have, so that sender is told (settleUnsure). */
const CUT_OFF_REASON: MessageReason = { ...UNCONFIRMED_REASON, params: { cutOff: 1 } }
/** Verdict reported back for a message the RECIPIENT took itself, by reading it
 *  through `cli_read_incoming` instead of waiting for it to be typed in.
 *
 *  Deliberately paired with `ok: true`, unlike {@link CANCELLED_REASON}. The
 *  message did arrive — an agent asked for it and got the text — so reporting a
 *  failure would leave the sender's row on `failed` and invite it to send the
 *  same instruction again, which is the one thing `cli_send` warns about. The
 *  reason rides along only to say HOW it arrived; every consumer of a positive
 *  report ignores it (see resolveRemoteDelivery). */
export const READ_REASON: MessageReason = { key: 'read' }
/** Verdict reported back for a message that was logged and never delivered.
 *
 *  Paired with `ok: true`, like {@link READ_REASON}: an ack did not fail, it
 *  was deliberately never typed into the recipient. The sender's
 *  cli_check_message would otherwise sit on `queued` forever and read as
 *  stuck. */
export const ACK_REASON: MessageReason = { key: 'ack' }

// ── Module-level singleton state ──────────────────────────────────────────
let deps: MessagingDeps | null = null
let seq = 0

function newBootUid(): string {
  const c = globalThis.crypto
  if (c?.getRandomValues) {
    const bytes = c.getRandomValues(new Uint8Array(8))
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
  }
  return Math.random().toString(16).slice(2, 18)
}

/** Per-boot prefix that makes `uid` unique across windows and reloads. */
let bootUid = newBootUid()

function nextMessageKeys(): { id: number; uid: string } {
  const id = ++seq
  return { id, uid: `${bootUid}:${id}` }
}

function toPersistedRow(m: AgentMessage): PersistedMessageRow {
  return {
    uid: m.uid,
    created_at: m.createdAt,
    status: m.status,
    sender: m.from,
    recipient: m.to,
    content: m.content,
    reason: m.reason ? encodeReason(m.reason) : undefined,
    delivered_at: m.deliveredAt,
    // A same-workspace row is stored as a plain one: `remote` is what marks a
    // restored row as cross-workspace, and nothing else reads it once restored.
    remote: m.sameWorkspace ? undefined : m.remote,
    remote_workspace: m.remoteWorkspace,
    sender_agent: m.fromAgent,
    recipient_agent: m.toAgent,
    kind: m.kind,
    reply_to: m.inReplyTo,
    correlation_id: m.correlationId,
    envelope_flags: m.envelopeFlags,
  }
}

function fromPersistedRow(row: PersistedMessageRow): AgentMessage {
  // A restored row keeps its persisted uid but takes a fresh local id: the
  // in-memory side maps are keyed by id and must stay collision-free.
  const m: AgentMessage = {
    id: ++seq,
    uid: String(row.uid),
    from: String(row.sender ?? ''),
    to: String(row.recipient ?? ''),
    content: String(row.content ?? ''),
    status: row.status,
    createdAt: Number(row.created_at) || 0,
  }
  if (row.reason) m.reason = decodeReason(row.reason)
  if (m.reason?.key === HELD_FOR_CHOICE) {
    delete m.reason
    m.heldForChoice = row.status === 'queued'
  }
  if (row.delivered_at != null) m.deliveredAt = row.delivered_at
  if (row.remote) m.remote = row.remote
  if (row.remote_workspace) m.remoteWorkspace = row.remote_workspace
  if (row.sender_agent) m.fromAgent = row.sender_agent
  if (row.recipient_agent) m.toAgent = row.recipient_agent
  if (row.kind === 'notice' || row.kind === 'fallback' || row.kind === 'ack') m.kind = row.kind
  if (row.reply_to) m.inReplyTo = row.reply_to
  if (row.correlation_id) m.correlationId = row.correlation_id
  if (row.envelope_flags) m.envelopeFlags = row.envelope_flags
  return m
}

const messages = ref<AgentMessage[]>([])
/** `messages` by id, holding the same reactive rows. pump() looks up every
 *  queued row every second, and a linear scan per lookup made a long backlog
 *  cost queue × log on each tick. Kept in step wherever the log is assigned. */
const messageById = new Map<number, AgentMessage>()
function reindexMessages(): void {
  messageById.clear()
  for (const m of messages.value) messageById.set(m.id, m)
}
const paused = ref(false)

const nameByPane = new Map<string, string>()
const paneByName = new Map<string, string>()
/** Each registered pane's CLI vendor (agentKey), for stamping messages. */
const agentByPane = new Map<string, string>()
/** Each registered pane's workspace, when its caller named one. */
const workspaceByPane = new Map<string, string>()
/** Restored rows the previous window left queued, by message id, with the
 *  workspace their recipient belonged to. A pane of that workspace registering
 *  under the row's recipient name takes them back; see reviveRestored(). */
const revivable = new Map<number, string>()
/** Every row this window has held, still listed or not: read from the store again, where
 *  its outcome may not be written yet, it is not taken for one that still waits. */
const heldUids = new Set<string>()
/** When the snapshot that filled {@link revivable} arrived. */
let revivableSince = 0
/** Notices about messages a restart lost, per sending pane: a restart can lose
 *  many at once, and one notice per message would wake the sender each time.
 *  See flushLostNotices(). */
const lostNotices = new Map<string, string[]>()
let lostNoticesAt = 0
const LOST_NOTICE_QUIET_MS = 2_000
const LOST_NOTICE_MAX = 20
/** FIFO of message ids per target paneId. */
const queues = new Map<string, number[]>()
/** Target paneIds with an injection currently in flight. */
const delivering = new Set<string>()
/** Envelope text per message id (not shown in the log panel). */
const envelopes = new Map<number, string>()
/** Ids of terminal messages to type without Enter (cli_send submit: false).
 *  Ids are never reused, so an entry left behind cannot misfire. */
const prefills = new Set<number>()
/** Ids of a person's own messages (a chat channel), queued in the user lane:
 *  the front of a pane's queue, behind only the message already going in.
 *  Cleared when the message settles (ackInbound). */
const userLane = new Set<number>()
/** User-lane messages a pane has taken in a row while an agent message waited;
 *  at USER_LANE_BURST the next
 *  agent message goes first, so a chat forwarding a flood cannot starve it. */
const userStreak = new Map<string, number>()
const USER_LANE_BURST = 5
/** The person's own message each pane last took. Until its turn ends, or
 *  USER_TURN_MAX_MS, other messages wait: the agent carries the instruction out first.
 *  Typed in mid-turn, claude may start on it only after that turn: once its log shows it, `at`
 *  is the log's time and `taken` when this window heard. Until then an end counts UNTAKEN_MS later. */
const userTurns = new Map<string, { said: number; at: number; head: string; taken: number }>()
export const USER_TURN_MAX_MS = 5 * 60_000
export const UNTAKEN_MS = 10_000
/** One side's message, as the loop guard remembers it. */
interface LoopTurn { side: string; words: Set<string>; at: number }
/** Loop-guard state per unordered pair; see LOOP_ECHO_THRESHOLD. */
const pairLoops = new Map<string, { turns: LoopTurn[]; echoes: number; pausedUntil: number }>()
/** Senders already told a target is backed up, by target pane id. */
const backlogWarned = new Map<string, Set<string>>()
/** Messages waiting per pane, as a reactive copy for the pane header. The
 *  queues themselves stay plain Maps; pump() refreshes this every second. */
const queuedCounts = shallowRef<Readonly<Record<string, number>>>({})
/** msgKeys this window has already accepted, newest last. The backend
 *  broadcasts each routed message exactly once, but a window holding two
 *  sockets (a connect() race) hears every broadcast twice — and each copy
 *  would otherwise become its own queued row, injected back to back. */
const acceptedMsgKeys = new Set<string>()
const ACCEPTED_MSG_KEYS_CAP = 500
/** Outbound cross-workspace messages awaiting a delivery report, by msgKey.
 *  `askedAt` is when the backend was last asked about one; `away` marks one
 *  sent to another device. */
const remoteOutbound = new Map<string, { id: number; sentAt: number; askedAt?: number; away?: boolean }>()
/** Inbound cross-workspace messages to report back on, message id → msgKey. */
const remoteInbound = new Map<number, string>()
let stillHeldSaidAt = 0
/** Queued messages nothing goes ahead of (SendOptions.staysFirst). */
const staysFirst = new Set<number>()
/** Messages delivered here with UNCONFIRMED_REASON, by id: the pane they went
 *  into, and the msgKey to report the confirmation back on (absent for one sent
 *  from this window, whose row is the sender's own). */
const unconfirmedDeliveries = new Map<number, { paneId: string; msgKey?: string }>()
/** The message last typed into each pane, until its CLI's log shows it (confirmDelivery). */
const typedLast = new Map<string, number>()
/** Outbound messages that settled as unconfirmed or as never reported, by
 *  msgKey, so a later delivery report can still find the row. */
const unconfirmedOutbound = new Map<string, number>()
/** Message ids by the correlation id their envelope handed out, so a reply that
 *  echoes one back can be linked to the message it answers. Populated wherever
 *  an envelope is rendered; pruned by expireCorrelations(). */
const correlations = new Map<string, { id: number; sentAt: number }>()
/** Messages a recipient has reserved but not yet consumed, by message id. See
 *  reserveIncoming(); `reservedAt` is what expireReadReservations() reads. */
const readReserved = new Map<number, { paneId: string; reservedAt: number }>()
/** Messages withdrawn while `delivering` on a `pty-blocked` hold — the one
 *  in-flight state a cancel can still reach, because the pane has not read
 *  the text yet. The injection polls this and clears what it wrote. */
const cancelRequested = new Set<number>()
/** How many times each queued message's push has come back `unclear`, by
 *  message id. Compared against {@link PUSH_UNCLEAR_LIMIT} in pumpPane();
 *  cleared when the message gets out or leaves the queue. */
const pushUnclearCount = new Map<number, number>()
/** Queued messages whose last push got no answer, by message id: the push id
 *  to ask under again, the channel it went to, and when its first attempt
 *  started. Cleared when an answer comes, or the message leaves the queue. */
const pushLost = new Map<number, { pushId: string; kind: string; since: number }>()
/** Numbers each push attempt, so every attempt but a re-ask has its own id. */
let pushAttempts = 0
/** How many deliveries of each queued message have timed out against a
 *  backend that did not answer the write, by message id. Compared against
 *  {@link INJECT_TIMEOUT_RETRY_LIMIT} in pumpPane(). */
const injectTimeoutCount = new Map<number, number>()

function configureMessaging(d: MessagingDeps): void {
  deps = d
}

// ── Name registry ──────────────────────────────────────────────────────────
/** Whether a handle claims {@link NOTICE_SENDER}. Case-insensitive: the point
 *  is that no pane answers to the name Navide speaks under, and `navide` reads
 *  as that name to everyone involved. */
function isReservedName(name: string): boolean {
  return name.toLowerCase() === NOTICE_SENDER.toLowerCase()
}

/** A free handle for `base`. The reserved handle counts as taken even though no
 *  pane holds it, so claiming it takes a suffix exactly like colliding with
 *  another pane does. */
function uniqueHandle(base: string): string {
  return uniqueMessagingName(isReservedName(base) ? `${base}-2` : base, paneByName.keys())
}

function registerPane(paneId: string, agentKey: string, preferredName?: string, workspacePath?: string): string {
  // Trailing slash dropped, as the backend stamps it (agent_messaging._normalize_workspace).
  if (workspacePath) workspaceByPane.set(paneId, workspacePath.replace(/\/+$/, '') || workspacePath)
  const existing = nameByPane.get(paneId)
  if (existing) return existing
  // A requested handle (persisted name / pane title) keeps its base and only
  // gains a -N suffix on collision; with no valid request, use <agent>-N.
  const base = preferredName ? normalizeMessagingName(preferredName) : null
  const name = base ? uniqueHandle(base) : defaultMessagingName(agentKey, paneByName.keys())
  nameByPane.set(paneId, name)
  paneByName.set(name, paneId)
  agentByPane.set(paneId, agentKey)
  reviveRestored(paneId)
  return name
}

/** The CLI vendor behind a handle, or undefined when it is not a local pane. */
function agentOfName(name: string): string | undefined {
  const paneId = paneByName.get(name)
  return paneId ? agentByPane.get(paneId) : undefined
}

/** Re-derive a pane's handle from a new base (its title). Collision-suffixed;
 *  an empty/invalid base falls back to the `<agent>-N` default. Returns the new
 *  handle, or null when the pane is not in the registry (plain terminal). */
function setDerivedName(paneId: string, base: string | null, agentKey: string): string | null {
  const current = nameByPane.get(paneId)
  if (current === undefined) return null
  // Free the current name first so the base can reclaim it (or take a suffix
  // relative to OTHER panes only).
  paneByName.delete(current)
  const norm = base ? normalizeMessagingName(base) : null
  const name = norm ? uniqueHandle(norm) : defaultMessagingName(agentKey, paneByName.keys())
  nameByPane.set(paneId, name)
  paneByName.set(name, paneId)
  return name
}

function renamePane(paneId: string, rawName: string): boolean {
  const name = normalizeMessagingName(rawName)
  if (!name) return false
  const current = nameByPane.get(paneId)
  if (name === current) return true
  // Rejected rather than suffixed: a manual rename is an explicit choice, and
  // the caller already handles a refusal by asking for another name.
  if (isReservedName(name) || paneByName.has(name)) return false
  if (current) paneByName.delete(current)
  nameByPane.set(paneId, name)
  paneByName.set(name, paneId)
  return true
}

/** A first task no pane gave: there is no sender to tell that it was lost. */
const isUsersOpening = (m: AgentMessage | undefined): m is AgentMessage => isOpening(m) && m?.from === NOTICE_SENDER

/** Lost first tasks the user was asked to give again (openingLost). */
const toldLost = new Set<number>()

function tellOpeningLost(paneId: string, id: number, moved = false): void {
  const m = findMessage(id)
  if (isUsersOpening(m) && deps?.openingLost?.(paneId, m.to, moved)) toldLost.add(id)
}

function unregisterPane(paneId: string, reason: MessageReason = { key: 'pane-closed' }, movesWindow = false): void {
  if (ending.has(paneId)) parkQueue(paneId, ending.get(paneId)!)
  const q = queues.get(paneId) ?? []
  for (const [i, id] of q.entries()) {
    // One going in, or whose push had no answer, may have been read. A pane that
    // moves window loses the rest too: the other window takes up no failed row.
    const lost = !(i === 0 && delivering.has(paneId)) && !pushLost.has(id) && !isReadReserved(id)
      && findMessage(id)?.status === 'queued'
    failMessage(id, reason)
    if (lost) tellOpeningLost(paneId, id, movesWindow)
    // Undelivered cross-workspace messages must not leave the sending window
    // waiting for a report that will never come.
    ackInbound(id, false, reason)
    // Including anything reserved for a read: the queue is going away, so the
    // reservation has nothing left to hold and no settle to wait for.
    readReserved.delete(id)
  }
  queues.delete(paneId)
  delivering.delete(paneId)
  typedLast.delete(paneId)
  userTurns.delete(paneId)
  for (const [id, entry] of unconfirmedDeliveries) {
    if (entry.paneId === paneId) unconfirmedDeliveries.delete(id)
  }
  const name = nameByPane.get(paneId)
  if (name) paneByName.delete(name)
  nameByPane.delete(paneId)
  agentByPane.delete(paneId)
  workspaceByPane.delete(paneId)
}

/** Move a pane's undelivered messages onto the id that replaces it. Opening a
 *  restore placeholder (and rebuilding a pane) spawns the replacement under a
 *  fresh id and then releases the old one through unregisterPane, which fails
 *  whatever is still queued as 'pane-closed' — so a message cli_send promised
 *  would wait for the pane to be opened was lost the moment it was. Call this
 *  before that release. A head already being injected into the old pane stays
 *  where it is: that attempt finishes against the pane it started on. */
function handOverQueue(fromPaneId: string, toPaneId: string): void {
  if (!fromPaneId || !toPaneId || fromPaneId === toPaneId) return
  deps?.onQueueHandOver?.(fromPaneId, toPaneId)
  const q = queues.get(fromPaneId)
  if (!q || q.length === 0) return
  const kept = delivering.has(fromPaneId) ? q.slice(0, 1) : []
  const moved = q.slice(kept.length)
  if (moved.length === 0) return
  for (const id of moved) {
    const reserved = readReserved.get(id)
    if (reserved) reserved.paneId = toPaneId
  }
  queues.set(toPaneId, [...(queues.get(toPaneId) ?? []), ...moved])
  if (kept.length) queues.set(fromPaneId, kept)
  else queues.delete(fromPaneId)
}

/** Panes whose CLI is being ended while the pane itself stays, and the key
 *  their queue is parked under once it is gone (parkWhileEnding). */
const ending = new Map<string, string>()

/** Run `end`, which ends a pane's CLI and unregisters the pane, for a pane that
 *  comes back (a reclaim, a rebuild): nothing is handed to the CLI meanwhile,
 *  and what is queued when it unregisters waits under `parkUnder` instead of
 *  failing as 'pane-closed'. The caller hands that queue on (handOverQueue). */
async function parkWhileEnding(paneId: string, parkUnder: string, end: () => Promise<void>): Promise<void> {
  ending.set(paneId, parkUnder)
  try {
    await end()
  } finally {
    ending.delete(paneId)
  }
}

/** Park a queue whose CLI has just ended. A message that was going in, or whose
 *  push had no answer, may have been read: it is never sent again. One whose
 *  typing timed out was never submitted, so it goes with the rest. */
function parkQueue(paneId: string, parkUnder: string): void {
  const kept = (queues.get(paneId) ?? []).filter((id, i) => {
    if (!(i === 0 && delivering.has(paneId)) && !pushLost.has(id)) return true
    const m = findMessage(id)
    if (m) ackInbound(id, false, settleUnsure(m))
    return false
  })
  queues.set(paneId, kept)
  delivering.delete(paneId)
  handOverQueue(paneId, parkUnder)
}

/** The CLI ended while this message was going in: unconfirmed, and its sender
 *  is told to look before sending it again. */
function settleUnsure(m: AgentMessage): MessageReason {
  markUnconfirmed(m)
  envelopes.delete(m.id)
  notifySenderOfFailure(m)
  return CUT_OFF_REASON
}

/** Failures that prove the text never reached the pane: it closed or exited
 *  first, or the injection itself failed. A successor is owed these; a loop
 *  pause or an unknown target is not its to undo. */
const SUCCESSION_RESEND_KEYS = new Set(['pane-closed', 'pane-exited', 'inject-failed', 'inject-error'])
/** Failures after which the text may well have gone in (the confirmation timed
 *  out): never sent twice, only listed for the successor to check. */
const SUCCESSION_UNSURE_KEYS = new Set(['inject-timeout', 'push-stuck'])
/** How old a failed row may be and still concern the pane that took its target over. */
const SUCCESSION_RESEND_WINDOW_MS = 3_600_000
const SUCCESSION_PREVIEW_CHARS = 80

/** Whether a row's text came from outside this window's panes, by the same
 *  reading requeueRestored fences it with: flagged external, routed in with no
 *  record of how (fenced as external then too), or sent from a chat. */
function isExternalRow(m: AgentMessage): boolean {
  const flags = (m.envelopeFlags ?? '').split(' ')
  if (flags.includes('external')) return true
  if (m.correlationId && !flags.includes('routed')) return true
  return isChannelTarget(m.from)
}

function clockOf(ms: number): string {
  const d = new Date(ms)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

/** A closed pane was taken over (pane succession, after handOverQueue): what
 *  surely failed to reach it in the last hour goes to the successor, as a
 *  possible second copy (requeueRestored's envelope says so); what may have
 *  reached it is listed in one notice for the successor to check. Notices, acks
 *  and report fallbacks stay where they are. Returns how many were requeued. */
function handOverFailed(fromName: string, toPaneId: string): number {
  const toName = nameByPane.get(toPaneId)
  if (!deps || !fromName || !toName) return 0
  const since = deps.now() - SUCCESSION_RESEND_WINDOW_MS
  let moved = 0
  const unsure: AgentMessage[] = []
  for (const m of [...messageById.values()]) {
    if (m.status !== 'failed' || m.to !== fromName || m.kind || m.createdAt < since || !m.reason) continue
    if (toldLost.has(m.id)) continue // the user gives it again
    if (SUCCESSION_RESEND_KEYS.has(m.reason.key)) {
      requeueRestored(toPaneId, m)
      moved++
    } else if (SUCCESSION_UNSURE_KEYS.has(m.reason.key)) {
      unsure.push(m)
    }
  }
  if (unsure.length) {
    // A notice goes in as written, with no fence: content from outside (a chat,
    // another device, a row whose origin was not stored) is named, never quoted.
    const lines = unsure.map((m) => {
      if (isExternalRow(m)) return `- 來自 ${m.from}（${clockOf(m.createdAt)}）：外部內容，不在這裡列出原文`
      const text = m.content.replace(/\s+/g, ' ').trim()
      const preview = text.length > SUCCESSION_PREVIEW_CHARS ? `${text.slice(0, SUCCESSION_PREVIEW_CHARS)}…` : text
      return `- 來自 ${m.from}：${preview}`
    })
    sendMessage(NOTICE_SENDER, toName,
      `交接提醒：你接手了已關閉的分格「${fromName}」。以下 ${unsure.length} 則訊息送出後沒有確認，` +
        `可能已經送到，也可能沒有，所以沒有重送，請自行確認：\n${lines.join('\n')}`,
      { kind: 'notice' })
  }
  return moved
}

function nameOf(paneId: string): string | null {
  return nameByPane.get(paneId) ?? null
}

function paneIdOf(name: string): string | null {
  return paneByName.get(name) ?? null
}

/** A free handle near `base` (base itself, or `base-2`, `base-3`…). Used to
 *  pre-fill the collision-resolution prompt on a manual rename. */
function suggestName(base: string): string {
  return uniqueHandle(base)
}

// ── Queue ──────────────────────────────────────────────────────────────────
function findMessage(id: number): AgentMessage | undefined {
  return messageById.get(id)
}

function failMessage(id: number, reason: MessageReason): void {
  const m = findMessage(id)
  if (m && m.status !== 'delivered') {
    m.status = 'failed'
    m.reason = reason
    delete m.hold
    deps?.persistUpdate?.([{ uid: m.uid, status: 'failed', reason: encodeReason(reason) }])
    notifySenderOfFailure(m)
  }
  envelopes.delete(id)
  pushUnclearCount.delete(id)
  pushLost.delete(id)
  injectTimeoutCount.delete(id)
}

/**
 * Tell the SENDING pane that its message bounced.
 *
 * An agent writing bare-line `---MSG-START---` blocks has no other way to learn
 * this: the failure is otherwise only visible in the user's Messages panel. The
 * notice goes out as an ordinary message, so it takes the same queue, idle gate
 * and verified injection as everything else rather than a private path.
 *
 * Skipped for anything whose sender is not a live CLI pane in this window: an
 * inbound row from another window (that window is told by reportDelivery and
 * notifies its own pane), a closed pane (not in the registry), a plain terminal
 * (sendMessage fails a notice addressed to one rather than typing it),
 * an MCP client (which polls `cli_check_message` instead), and a notice itself —
 * a bounced notice is logged and left there, never answered with another.
 */
function notifySenderOfFailure(m: AgentMessage): void {
  if (!deps || !m.reason) return
  if (m.kind === 'notice') return
  // Not for a closed pane: whoever takes it over is still given the message
  // (handOverFailed), and a sender told it failed would send it twice. Nor for
  // what the backend tells the sender itself (_LOST_REASONS, server.py), nor
  // when the outbound row is here as well: that one tells the sender.
  if (m.remote === 'inbound'
    && (['pane-closed', 'delivery-failed', HYDRATE_LOST_REASON.key].includes(m.reason.key)
      || remoteOutbound.has(m.correlationId ?? ''))) return
  const sender = m.remote === 'inbound' ? m.localSender : m.from
  const senderId = sender === undefined ? undefined : paneByName.get(sender)
  // Whoever opened the pane from another workspace: told in the pane's own name,
  // while it still has one, as nothing else can leave this window.
  const openedFromAway = !senderId && isOpening(m) && isQualifiedTarget(sender ?? '')
  if (!sender || !(senderId || openedFromAway)) return
  const t = i18n.global.t
  // no-report: its target may still be holding it, and send it later.
  const text = m.reason.key === UNCONFIRMED_REASON.key || m.reason.key === NO_REPORT_REASON.key
    ? renderUnsureNotice(m.to, t('msg.notice-unsure-title'), t('msg.notice-unsure', { name: m.to }), m.content)
    : renderFailureNotice(m.to, reasonToEnglish(m.reason.key, m.reason.params), m.content)
  if (!senderId) sendMessage(m.to, sender, text)
  else if (m.reason.key === HYDRATE_LOST_REASON.key) noteLostMessage(senderId, text)
  else sendMessage(NOTICE_SENDER, sender, text, { kind: 'notice' })
}

function noteLostMessage(senderPaneId: string, text: string): void {
  lostNotices.set(senderPaneId, [...(lostNotices.get(senderPaneId) ?? []), text])
  lostNoticesAt = deps?.now() ?? 0
}

/** One notice per sender for everything that was lost together. A sender that
 *  is closed or not opened gets none: the outcome is on record, and nothing is
 *  opened to say it. */
function flushLostNotices(now: number): void {
  if (lostNotices.size === 0 || now - lostNoticesAt < LOST_NOTICE_QUIET_MS) return
  for (const [paneId, texts] of lostNotices) {
    const name = nameByPane.get(paneId)
    if (!name || deps?.isPaneOpen?.(paneId) === false) continue
    const more = texts.length - LOST_NOTICE_MAX
    const shown = texts.slice(0, LOST_NOTICE_MAX)
    if (more > 0) shown.push(`(${more} more not delivered either.)`)
    sendMessage(NOTICE_SENDER, name, shown.join('\n\n'), { kind: 'notice' })
  }
  lostNotices.clear()
}

/**
 * Tell the SENDING pane that its message is still queued, once it has been
 * waiting long enough that "it is on its way" has stopped being a useful thing
 * to assume.
 *
 * Same audience and same path as a failure notice, and the same exclusions —
 * with one addition: a message that already produced one of these does not
 * produce another, so a target that stays busy for an hour costs its senders
 * one notice each rather than one a second.
 *
 * This is where the still-held warning lives for EVERY sender that is a pane,
 * whichever way the message was sent. The backend tracks only `cli_send`
 * messages and could warn about those alone; the queue, the sender's name and
 * the injection path are all here, so nothing is gained by splitting the job in
 * two and a message would risk being reported twice.
 */
function notifyStaleHolds(now: number): void {
  if (!deps) return
  // Copied first: each notice appends to the log being iterated.
  for (const m of [...messages.value]) {
    if (m.status !== 'queued' || m.staleNotified) continue
    if (m.kind === 'notice' || m.remote === 'inbound') continue
    // A pane that waits for the user can do so for hours: said at once.
    if (now - m.createdAt < STALE_HOLD_MS && m.hold?.key !== 'folder-ask' && m.hold?.key !== 'session-choice') continue
    if (!paneByName.has(m.from)) continue
    m.staleNotified = true
    sendMessage(
      NOTICE_SENDER,
      m.from,
      renderStaleNotice(
        m.to,
        holdToEnglish(m.hold?.key ?? 'busy', { n: m.hold?.n ?? 0 }),
        Math.round((now - m.createdAt) / 60_000),
        m.content,
      ),
      { kind: 'notice' },
    )
  }
}

/**
 * Explain a target's queue: the head carries why the gate is closed (null when
 * it is open and the head is about to go out), everything behind it carries its
 * own position. Only `queued` rows are annotated — a row that already moved on
 * has an outcome to show instead.
 */
function annotateHold(q: number[], headKey: string | null): void {
  q.forEach((id, i) => {
    const m = findMessage(id)
    if (!m || m.status !== 'queued') return
    // Any other key says nothing of the pick: a pane that opens is not held for it yet.
    const held = headKey === HELD_FOR_CHOICE || (headKey !== null && !!m.heldForChoice)
    if (held !== !!m.heldForChoice) {
      m.heldForChoice = held
      deps?.persistUpdate?.([{ uid: m.uid, reason: held ? encodeReason({ key: HELD_FOR_CHOICE }) : '' }])
    }
    if (i > 0) setHold(m, { key: 'behind', n: i }, q.length)
    else if (headKey) setHold(m, { key: headKey }, q.length)
    else setHold(m, undefined)
  })
}

/** Assign only on a real change. pump() re-annotates every second, and a fresh
 *  object each tick would invalidate the log panel on every one of them even
 *  though nothing it displays moved. */
function setHold(m: AgentMessage, hold: MessageHold | undefined, queued?: number): void {
  if (m.hold?.key === hold?.key && m.hold?.n === hold?.n) return
  // A person's own message reports its position too: the chat is told where
  // it stands in the queue, and that moves as messages ahead of it go in.
  const report = m.hold?.key !== hold?.key || userLane.has(m.id)
  if (hold) m.hold = hold
  else delete m.hold
  if (report) reportHoldChange(m, hold, queued)
}

/**
 * Report a hold change for a message the backend tracks by `msgKey` — one that
 * arrived through `agent_msg.deliver`, so an MCP `cli_send` or another window's
 * send. A message between two panes of this window is known nowhere else and
 * has nobody to tell.
 *
 * Only a changed hold KEY is worth the round trip: `n` moving as the queue
 * drains says nothing about why the head is stuck, and pump() re-annotates
 * every second. The exception is a user-lane message, whose position the chat
 * is shown (see setHold). Delivery clears the hold on the backend's side, so there is
 * nothing to send when a message leaves the queue.
 */
function reportHoldChange(m: AgentMessage, hold: MessageHold | undefined, queued?: number): void {
  const msgKey = remoteInbound.get(m.id)
  if (msgKey === undefined) return
  deps?.reportHold?.(msgKey, hold && queued !== undefined && userLane.has(m.id) ? { ...hold, queued } : hold ?? null)
}

/** Say what still waits here: its senders and the backend give up on silence. */
function reportStillHeld(): void {
  stillHeldSaidAt = deps?.now() ?? 0
  const held = [...remoteInbound].filter(([id]) => ['queued', 'delivering'].includes(findMessage(id)?.status ?? ''))
  if (held.length) deps?.reportStillHeld?.(held.map(([, msgKey]) => msgKey))
}

/** Say again what waits here: the backend knows it only in memory, and may have
 *  restarted. For every new connection, once the window has announced itself. */
function repeatHolds(): void {
  for (const id of remoteInbound.keys()) {
    const m = findMessage(id)
    if (m?.status === 'queued') reportHoldChange(m, m.hold)
  }
  reportRestored()
}

/** Say which messages a reload left waiting for their pane, and for how long:
 *  they are on no queue yet, and the backend would take them for lost. */
function reportRestored(): void {
  if (!deps) return
  const now = deps.now()
  const forMs = revivableSince + reviveWindow() - now
  const msgKeys = [...revivable.keys()].flatMap((id) => {
    const m = findMessage(id)
    const maxAge = m?.heldForChoice ? REVIVE_CHOICE_MAX_AGE_MS : REVIVE_MAX_AGE_MS
    return m?.correlationId && now - m.createdAt <= maxAge ? [m.correlationId] : []
  })
  if (forMs > 0 && msgKeys.length) deps.reportRestored?.(msgKeys, forMs)
}

/** Mark a message as the answer to the one whose envelope handed out `corrId`.
 *  An id this window never handed out — expired, evicted, or issued by another
 *  window — leaves the message unlinked, which is exactly how a reply written
 *  without a `re:` field behaves. */
function linkReply(m: AgentMessage, corrId: string): void {
  const rec = correlations.get(corrId)
  if (!rec) return
  const original = findMessage(rec.id)
  if (original) m.inReplyTo = original.uid
}

/** Record which CLI vendor each side is, skipping the ones we cannot name. */
function stampAgents(m: AgentMessage, from?: string, to?: string): void {
  if (from) m.fromAgent = from
  if (to) m.toAgent = to
}

/** Another pane sent it. The pane is not stored: after a restart the CLI it ran, which is, says so. */
function sentByPane(m: AgentMessage | undefined): boolean {
  return !!(m?.fromPaneId || m?.fromAgent)
}

/** Re-persist a row whose fields were filled in after it was first logged (the
 *  cross-workspace route resolves the target asynchronously). The store upserts
 *  on `uid` and keeps the original insertion order, so this refreshes the row
 *  rather than duplicating it. */
function repersist(m: AgentMessage): void {
  deps?.persistAppend?.([toPersistedRow(m)])
}

/** Trim a log to LOG_CAP by dropping its OLDEST SETTLED rows. A queued or
 *  delivering row is never dropped, so a backlog longer than the cap keeps
 *  every waiting message and the log simply runs over until it drains. Nor is a
 *  restored row still waiting for its pane (it reads `failed` meanwhile). */
function capLog(list: AgentMessage[]): { kept: AgentMessage[]; evicted: AgentMessage[] } {
  let excess = list.length - LOG_CAP
  if (excess <= 0) return { kept: list, evicted: [] }
  const unsent = (m: AgentMessage): boolean => // the user has yet to see it was not sent
    m.status === 'failed' && (!!m.heldForChoice || m.reason?.key === CHOICE_EXPIRED_REASON.key)
  const kept: AgentMessage[] = []
  const evicted: AgentMessage[] = []
  for (const m of list) {
    if (excess > 0 && m.status !== 'queued' && m.status !== 'delivering' && !unsent(m) && !revivable.has(m.id)) {
      evicted.push(m)
      excess--
    } else kept.push(m)
  }
  return { kept, evicted }
}

function pushLog(m: AgentMessage): void {
  heldUids.add(m.uid)
  messages.value.push(m)
  // The reactive row, not `m`: a change made through findMessage must reach the panel.
  messageById.set(m.id, messages.value[messages.value.length - 1])
  if (messages.value.length > LOG_CAP) {
    const { kept, evicted } = capLog(messages.value)
    if (evicted.length) {
      messages.value = kept
      for (const e of evicted) {
        envelopes.delete(e.id)
        messageById.delete(e.id)
      }
    }
  }
  // The store prunes to the same 500 rows independently, so the eviction above
  // needs no counterpart write.
  deps?.persistAppend?.([toPersistedRow(m)])
}

/**
 * Merge a persisted snapshot (oldest-first) into the in-memory log.
 *
 * Restored rows are history only: envelopes, queues and the remote-ack maps are
 * in-memory and died with the previous window, so a row left `queued` or
 * `delivering` can never be delivered here — pumpPane() would silently drop it.
 * They are shown as `failed`, but the coercion is NEVER written back: the store
 * is global, so the same row may be live and about to deliver in another window,
 * and persisting `failed` over it would corrupt that window's log. A later
 * hydrate simply re-coerces.
 *
 * A row left `queued` whose recipient belonged to one of THIS
 * window's workspaces is the exception: one project lives in one window, so no
 * other window can be delivering it, and an App restart must not lose what was
 * waiting for a pane (the IDA commander's 18 queued messages). It is revived
 * once its pane registers again; see reviveRestored().
 */
function hydrateLog(rows: PersistedMessageRow[]): void {
  // Read again later, for one pane: that starts the time to claim over, so what
  // ran out of it is settled first.
  settleUnclaimedRestored()
  // The snapshot arrives asynchronously; anything this window already logged
  // wins over its persisted copy. The live object keeps its original `id`, which
  // envelopes/queues/remoteOutbound are keyed by — replacing it with a restored
  // copy would strand those bindings and leave a delivered message showing as
  // failed.
  const live = messages.value
  const restored = (rows ?? [])
    .filter((row) => !heldUids.has(String(row.uid)))
    .map(fromPersistedRow)
  for (const m of restored) heldUids.add(m.uid)
  const now = deps?.now() ?? Date.now()
  // Capped while the rows still read `queued`: a parked message older than the
  // newest rows must stay findable until it is revived or reported.
  const kept = capLog([...restored, ...live]).kept
  const workspaceByUid = new Map((rows ?? []).map((row) => [String(row.uid), row.recipient_workspace]))
  for (const m of restored) {
    if (m.status !== 'queued' && m.status !== 'delivering') continue
    // `delivering` may already have been typed in: reviving it could run it twice.
    const workspace = workspaceByUid.get(m.uid)
    if (m.status === 'queued' && workspace && m.remote !== 'outbound' && m.kind !== 'ack') {
      revivable.set(m.id, workspace)
    }
    m.status = 'failed'
    m.reason = HYDRATE_LOST_REASON
  }
  messages.value = kept
  reindexMessages()
  if (revivable.size === 0) return
  revivableSince = now
  reportRestored()
  for (const paneId of [...nameByPane.keys()]) reviveRestored(paneId)
}

/** `<workspace>\0<name>` of a pane that was not opened, since another one has
 *  its conversation -> that one's name. */
const passedOn = new Map<string, string>()

/** Restored rows waiting for the pane `from` go to the pane `to` instead,
 *  whether that one is registered already or comes back later. */
function passOnRestored(workspacePath: string, from: string, to: string): void {
  passedOn.set(`${workspacePath.replace(/\/+$/, '') || workspacePath}\0${from}`, to)
  const paneId = paneByName.get(to)
  if (paneId) reviveRestored(paneId)
}

/** The name of the pane a restored row is for: a pane that has the recipient's name
 *  comes first, and what a pane sent is not passed on to itself. */
function restoredFor(m: AgentMessage, workspace: string): string {
  const to = passedOn.get(`${workspace}\0${m.to}`)
  if (!to || workspaceByPane.get(paneByName.get(m.to) ?? '') === workspace) return m.to
  return m.from === to || m.from === `${workspace.split('/').pop()}/${to}` ? m.to : to
}

const reviveWindow = (): number => deps?.reviveWindowMs?.() ?? REVIVE_WINDOW_MS

/** Put the restored rows addressed to this pane back on its queue, each once.
 *  A row matches when the pane answers to its recipient name and belongs to the
 *  workspace the backend stamped on it. */
function reviveRestored(paneId: string): void {
  if (!deps || revivable.size === 0) return
  if (reviveWindowOver()) return
  const name = nameByPane.get(paneId)
  const workspace = workspaceByPane.get(paneId)
  if (!name || !workspace) return
  let late = false
  for (const [id, rowWorkspace] of [...revivable]) {
    const m = findMessage(id)
    if (!m || m.status !== 'failed') {
      revivable.delete(id)
      continue
    }
    if (rowWorkspace !== workspace || restoredFor(m, rowWorkspace) !== name) continue
    // Never typed into a shell again, nor this late: settleUnclaimedRestored
    // reports these.
    if (agentByPane.get(paneId) === TERMINAL_AGENT_KEY) continue
    if (deps.now() - m.createdAt > REVIVE_MAX_AGE_MS) {
      if (!m.heldForChoice) continue
      if (deps.now() - m.createdAt > REVIVE_CHOICE_MAX_AGE_MS) {
        failRestored(id, m, CHOICE_EXPIRED_REASON)
        continue
      }
      late = true
    }
    revivable.delete(id)
    requeueRestored(paneId, m)
  }
  // Known to wait only after the newer rows went back: the older go first again.
  if (late && !delivering.has(paneId)) {
    queues.get(paneId)?.sort((a, b) => Number(userLane.has(b)) - Number(userLane.has(a)) || findMessage(a)!.createdAt - findMessage(b)!.createdAt)
  }
}

function reviveWindowOver(): boolean {
  return !!deps && deps.now() - revivableSince > reviveWindow()
}

/** Whether nobody but this window can still be holding a restored row: its
 *  recipient is a pane here, or the whole workspace is this window's. */
function ownsRestored(m: AgentMessage, workspace: string): boolean {
  return workspaceByPane.get(paneByName.get(m.to) ?? '') === workspace || !!deps?.ownsWorkspace?.(workspace)
}

/** Once restored panes had their time to claim their rows, fail the rest and
 *  report it: they will never go in, and the sender still reads `queued`. */
function settleUnclaimedRestored(): void {
  if (revivable.size === 0 || !reviveWindowOver()) return
  const restored = new Set(workspaceByPane.values())
  for (const [id, workspace] of [...revivable]) {
    const m = findMessage(id)
    // This window's workspace, but none of its panes is back yet: wait for them.
    if (m && !restored.has(workspace) && ownsRestored(m, workspace)) continue
    // Held for the user's pick: it has three days, read again with its pane.
    if (m?.heldForChoice && ownsRestored(m, workspace) && deps!.now() - m.createdAt <= REVIVE_CHOICE_MAX_AGE_MS) continue
    revivable.delete(id)
    if (m?.status !== 'failed' || !ownsRestored(m, workspace)) continue
    failRestored(id, m, m.heldForChoice ? CHOICE_EXPIRED_REASON : HYDRATE_LOST_REASON)
  }
}

/** A restored row that will never go in: failed in the store, its sender told. */
function failRestored(id: number, m: AgentMessage, reason: MessageReason): void {
  revivable.delete(id)
  if (m.correlationId) {
    // A routed row: the backend knows its sender and tells it.
    if (!m.remote) m.sameWorkspace = true
    m.remote = 'inbound'
    remoteInbound.set(id, m.correlationId)
  }
  failMessage(id, reason)
  ackInbound(id, false, reason)
}

/** Rebuild the envelope of a restored row and queue it.
 *
 *  `queued` does not prove the message never went in: status writes are
 *  batched (200 ms), held in memory while the backend is away, and not awaited
 *  on exit. So the envelope says it may be a second copy. A routed row (it
 *  carries the sender's msg_key) is reported back under that key and fenced
 *  as it was the first time; a row from before that was stored is fenced as
 *  external content, never trusted. A plain terminal is never typed into
 *  again: whether a command was a prefill, and whether Guard refused it, was
 *  not stored, and a shell runs whatever reaches it.
 *
 *  Messages that reach the pane between the restart and the snapshot's arrival
 *  are already queued, so the revived ones go in after them. */
function requeueRestored(paneId: string, m: AgentMessage): void {
  if (agentByPane.get(paneId) === TERMINAL_AGENT_KEY) return
  const msgKey = m.correlationId
  const flags = (m.envelopeFlags ?? '').split(' ')
  const known = flags.includes('routed')
  const external = msgKey ? (known ? flags.includes('external') : true) : false
  const noReplyRoute = !!msgKey && known && flags.includes('no-reply-route')
  m.status = 'queued'
  delete m.reason
  const correlationId = msgKey ?? m.uid
  envelopes.set(
    m.id,
    isOpening(m) && !msgKey
      ? m.from === NOTICE_SENDER ? m.content : renderSpawnKickoff(m.content, m.from)
      : m.kind === 'notice'
        ? m.content
        : renderEnvelope(m.from, m.content, { correlationId, external, noReplyRoute, restored: true }),
  )
  correlations.set(correlationId, { id: m.id, sentAt: m.createdAt })
  if (msgKey) {
    remoteInbound.set(m.id, msgKey)
    acceptedMsgKeys.add(msgKey)
  }
  deps?.persistUpdate?.([{ uid: m.uid, status: 'queued' }])
  const q = queues.get(paneId) ?? []
  // A person's chat message keeps its place ahead of agent messages across a
  // restart, as it had before it.
  if (external && isChannelTarget(m.from)) enqueueUserLane(paneId, q, m.id)
  else if (isOpening(m)) enqueueOpening(paneId, q, m.id)
  else q.push(m.id)
  queues.set(paneId, q)
}

/** A pane's name as the loop guard knows it. A pane of this window keys on
 *  its exact handle — one may legitimately be named `fix/bug` and another
 *  `feat/bug`. Any other address keys on its last path segment, so the several
 *  spellings the backend accepts for one remote address (folder basename, path
 *  suffix, absolute path) all land on the same pair. */
function loopSide(name: string): string {
  if (paneByName.has(name)) return name
  const t = name.trim()
  const slash = t.lastIndexOf('/')
  return slash === -1 ? t : t.slice(slash + 1)
}

const CJK_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u

/** The words a message is compared by: lower-cased, CJK text split per
 *  character since it has no spaces. */
function loopWords(content: string): Set<string> {
  const words = new Set<string>()
  for (const w of content.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []) {
    if (CJK_RE.test(w)) for (const ch of w) words.add(ch)
    else words.add(w)
  }
  return words
}

function repeats(a: Set<string>, b: Set<string>): boolean {
  if (a.size === 0 && b.size === 0) return true
  let shared = 0
  for (const w of a) if (b.has(w)) shared++
  return shared / (a.size + b.size - shared) >= LOOP_SIMILARITY
}

function loopReason(pausedUntil: number, now: number): MessageReason {
  return { key: 'loop-paused', params: { minutes: Math.max(1, Math.ceil((pausedUntil - now) / 60_000)) } }
}

/**
 * Run one message past the ping-pong guard (see LOOP_ECHO_THRESHOLD). Returns
 * the reason to fail it with when it is part of a paused loop, or null — and
 * records it — when it may go. Navide's own notices, acks (never injected, so
 * they cannot provoke an answer) and anything else outside an agent pair are
 * not passed in.
 */
function checkLoop(from: string, to: string, content: string, now: number): MessageReason | null {
  const a = loopSide(from)
  const b = loopSide(to)
  const key = a < b ? `${a}\u0000${b}` : `${b}\u0000${a}`
  let st = pairLoops.get(key)
  if (st && st.pausedUntil && now >= st.pausedUntil) st = undefined
  if (!st) {
    st = { turns: [], echoes: 0, pausedUntil: 0 }
    pairLoops.set(key, st)
  }
  st.turns = st.turns.filter((t) => now - t.at < LOOP_WINDOW_MS)
  const words = loopWords(content)
  if (st.pausedUntil) {
    if (st.turns.some((t) => repeats(t.words, words))) return loopReason(st.pausedUntil, now)
    // Something new from one side: the loop is broken, start over.
    st = { turns: [], echoes: 0, pausedUntil: 0 }
    pairLoops.set(key, st)
  }
  const last = st.turns.at(-1)
  let ownLast: LoopTurn | undefined
  for (let i = st.turns.length - 1; i >= 0 && !ownLast; i--) if (st.turns[i].side === a) ownLast = st.turns[i]
  st.echoes = last && last.side !== a && ownLast && repeats(ownLast.words, words) ? st.echoes + 1 : 0
  st.turns.push({ side: a, words, at: now })
  if (st.turns.length > LOOP_HISTORY) st.turns.splice(0, st.turns.length - LOOP_HISTORY)
  if (st.echoes < LOOP_ECHO_THRESHOLD) return null
  st.pausedUntil = now + LOOP_PAUSE_MS
  const reason = loopReason(st.pausedUntil, now)
  deps?.notifyLoopPaused?.(from, to, Number(reason.params?.minutes))
  return reason
}

/** Tell a pane's sender, once per backlog, that its message joined a long
 *  queue — see BACKLOG_NOTICE_AT. Called right after the message is queued. */
function noteBacklog(targetPane: string, msg: AgentMessage, q: number[]): void {
  if (q.length < BACKLOG_NOTICE_AT) {
    backlogWarned.delete(targetPane)
    return
  }
  if (msg.kind || msg.remote === 'inbound' || !paneByName.has(msg.from)) return
  const warned = backlogWarned.get(targetPane) ?? new Set<string>()
  if (warned.has(msg.from)) return
  warned.add(msg.from)
  backlogWarned.set(targetPane, warned)
  // The two-minute stale notice would only repeat this.
  msg.staleNotified = true
  sendMessage(
    NOTICE_SENDER,
    msg.from,
    renderStaleNotice(msg.to, holdToEnglish('behind', { n: q.length - 1 }), null, msg.content),
    { kind: 'notice' },
  )
}

/** Report an inbound cross-workspace message's outcome back to the sending
 *  window. Idempotent: only the first call for a message reports. */
function ackInbound(id: number, ok: boolean, reason: MessageReason | null): void {
  const msgKey = remoteInbound.get(id)
  if (msgKey === undefined) return
  remoteInbound.delete(id)
  userLane.delete(id)
  deps?.reportDelivery?.(msgKey, ok, reason)
}

export interface SendOptions {
  includeReplyHint?: boolean
  /** Correlation id the sender echoed back, when this message is a reply. */
  replyTo?: string
  /** Internal: marks a Navide-authored notice. See notifySenderOfFailure().
   *  'ack' marks a bare acknowledgement: logged for the user to read, never
   *  injected into the recipient's pane. */
  kind?: 'notice' | 'fallback' | 'ack'
  /** Open the target if it is a restore placeholder (an MSG block naming one
   *  pane): here through deps.openPlaceholder, in another window through the
   *  route's `openTarget`. */
  openTarget?: boolean
  /** With `openTarget`: the user sends it, so also while another pane runs the
   *  target's conversation. */
  evenIfRunning?: boolean
  /** A pane's first task, which something on its screen kept out: goes ahead of
   *  what is queued, typed as this text (`content` is the task on its own). */
  openingTask?: string
  /** It stays first while it waits: a person's message queues behind it, not ahead. */
  staysFirst?: boolean
}

/** A pane's first task that waited (SendOptions.openingTask). Kept on the row,
 *  so it stays one through a move of the queue, a reload and another window. */
const isOpening = (m: AgentMessage | undefined): boolean => !!m?.envelopeFlags?.split(' ').includes('opening')

/** Whether a pane's first task still waits in its queue. */
function openingWaits(paneId: string): boolean {
  return (queues.get(paneId) ?? []).some((id) => isOpening(findMessage(id)))
}

/** First in the queue, but behind a head that is just going in (pumpPane takes
 *  the first one off when it is) or reserved for a reader. */
function enqueueOpening(paneId: string, q: number[], id: number): void {
  q.splice(delivering.has(paneId) || isReadReserved(q[0]) ? 1 : 0, 0, id)
}

/** Whether `m` is a first task's own sender giving the same task: whoever opened
 *  the pane, or, when no pane did, something that is none either. */
function sameOpening(opening: AgentMessage, m: AgentMessage): boolean {
  if (opening.content.trim() !== m.content.trim()) return false
  if (opening.from !== NOTICE_SENDER) return opening.from === m.from
  return !!m.envelopeFlags?.split(' ').includes('external') && !isChannelTarget(m.from)
}

const OPENING_WAITS_REASON = rawReason(
  'not queued twice: the same task already waits as this pane\'s first message, or is just going in; it is sent once, by itself, do not send it again',
)

/** The first task in this queue that `m` only repeats: then `m` is withdrawn,
 *  and its sender told that the task is on its way. */
function repeatsOpening(q: readonly number[], m: AgentMessage): boolean {
  if (m.kind || !q.some((id) => id !== m.id && isOpening(findMessage(id)) && sameOpening(findMessage(id)!, m))) return false
  m.reason = OPENING_WAITS_REASON
  markCancelled(m)
  return true
}

/**
 * Validate and enqueue a message. Always returns the log entry; invalid sends
 * come back already `failed` with a reason.
 */
function sendMessage(from: string, to: string, content: string, opts: SendOptions = {}): AgentMessage {
  if (!deps) throw new Error('messaging not configured')
  const now = deps.now()
  const msg: AgentMessage = {
    ...nextMessageKeys(),
    from,
    to,
    content,
    status: 'queued',
    createdAt: now,
  }
  // Stamped before anything can reject the send: every rejection below runs
  // through failMessage, which must already see this row for what it is.
  if (opts.kind) msg.kind = opts.kind
  if (opts.openingTask !== undefined) msg.envelopeFlags = 'opening'
  msg.fromPaneId = paneIdOf(from) ?? undefined
  stampAgents(msg, agentOfName(from), agentOfName(to))
  // Linked before the row is logged so even a rejected reply shows what it was
  // answering.
  if (opts.replyTo) linkReply(msg, opts.replyTo)
  pushLog(msg)

  const targetPane = paneIdOf(to)
  if (!targetPane) {
    // A `<folder>/<pane>` target this window does not own may live in another
    // workspace window; anything else keeps failing straight away as before.
    if (deps.routeRemote && isQualifiedTarget(to)) {
      dispatchRemote(msg, from, to, content, now, opts.replyTo, opts.openTarget, opts.evenIfRunning)
      return msg
    }
    // A reply to a chat sender: the backend posts this turn's chat-addressed
    // blocks to the pane's bound chat itself (channels/manager.py _send_reply),
    // so there is nothing to send here and nothing to fail.
    if (isChannelTarget(to)) {
      markHandedToChannel(msg)
      return msg
    }
    failMessage(msg.id, { key: 'unknown-target', params: { to } })
    return msg
  }
  if (from === to) {
    failMessage(msg.id, { key: 'self-send' })
    return msg
  }
  if (msg.kind === 'ack') {
    // Never enqueued, so pumpPane can never reach it and deliverAgentMessage is
    // never called: this is the only point that can guarantee the recipient's
    // input box is left alone. The row stays in the log for the user to read.
    // Nor is it run past the loop guard: an ack the recipient never sees
    // cannot provoke an answer.
    markLoggedOnly(msg)
    return msg
  }
  const loop = msg.kind || from === NOTICE_SENDER ? null : checkLoop(from, to, content, now)
  if (loop) {
    failMessage(msg.id, loop)
    return msg
  }
  const q = queues.get(targetPane) ?? []
  // Sent again before this one could wait: that copy is the first task now.
  const resent = isOpening(msg) ? q.map(findMessage).find((m) => m && !m.kind && sameOpening(msg, m)) : undefined
  if (resent) {
    resent.envelopeFlags = [resent.envelopeFlags, 'opening'].filter(Boolean).join(' ')
    markCancelled(msg)
    return msg
  }
  if (repeatsOpening(q, msg)) {
    if (msg.fromPaneId) sendMessage(NOTICE_SENDER, from, `[Navide] message to ${to} ${reasonToEnglish(msg.reason!.key, msg.reason!.params)}`, { kind: 'notice' })
    return msg
  }
  const toTerminal = agentByPane.get(targetPane) === TERMINAL_AGENT_KEY
  // Any labelled message left here (a notice or a fallback report; an ack
  // returned above) is prose for an agent, never a command line.
  if (toTerminal && msg.kind) {
    failMessage(msg.id, TERMINAL_NOTICE_REASON)
    return msg
  }
  if (toTerminal) {
    // A shell runs exactly what it is given: the body alone, unsanitized, and
    // no correlation id — nothing in a shell can echo one back.
    envelopes.set(msg.id, content)
  } else if (opts.openingTask !== undefined) {
    // Word for word what is typed into a pane that takes it at once.
    envelopes.set(msg.id, opts.openingTask)
  } else if (msg.kind === 'notice') {
    // A notice is Navide's own text, already in the form the pane must see: its
    // first line says "delivery failed", which is how an agent tells it apart
    // from a message. An envelope would bury that under `from: Navide` and ask
    // for a reply to a handle nothing can address — so it is injected verbatim,
    // and hands out no correlation id, because it is not a message to answer.
    envelopes.set(msg.id, content)
  } else {
    // `uid` is already unique across windows and reloads, so it doubles as the
    // correlation id for a locally delivered message.
    envelopes.set(
      msg.id,
      renderEnvelope(from, content, {
        includeReplyHint: opts.includeReplyHint,
        correlationId: msg.uid,
      }),
    )
    correlations.set(msg.uid, { id: msg.id, sentAt: now })
  }
  if (opts.staysFirst) staysFirst.add(msg.id)
  if (isOpening(msg)) enqueueOpening(targetPane, q, msg.id)
  else q.push(msg.id)
  queues.set(targetPane, q)
  deps.reportQueued?.(targetPane, msg.fromPaneId ?? '')
  noteBacklog(targetPane, msg, q)
  const senderPane = msg.kind === 'notice' ? null : paneIdOf(from)
  if (senderPane) deps.noteSentLocally?.(senderPane, targetPane)
  if (opts.openTarget) deps.openPlaceholder?.(targetPane, opts.evenIfRunning)
  return msg
}

// ── Cross-workspace routing ────────────────────────────────────────────────
/** Turn a rejected route into a displayable reason: prefer the backend's code
 *  so the log localizes, fall back to its English sentence (a backend older
 *  than the code), and finally to the target that could not be resolved. */
function routeFailureReason(result: RouteResult, to: string): MessageReason {
  if (result.errorCode) return { key: result.errorCode, params: result.errorParams }
  if (result.error) return rawReason(result.error)
  return { key: 'unknown-target', params: { to } }
}

/**
 * Hand a `<folder>/<pane>` target to the backend registry. The message stays
 * `queued` here until the receiving window reports back, so the log reflects
 * what actually happened rather than assuming success. The loop guard applies
 * exactly as it does locally; the queue belongs to the receiving window.
 */
function dispatchRemote(
  msg: AgentMessage,
  from: string,
  to: string,
  content: string,
  now: number,
  replyTo?: string,
  openTarget?: boolean,
  evenIfRunning?: boolean,
): void {
  const routeRemote = deps?.routeRemote
  if (!routeRemote) {
    failMessage(msg.id, { key: 'unknown-target', params: { to } })
    return
  }
  const fromPaneId = paneIdOf(from)
  if (!fromPaneId) {
    failMessage(msg.id, { key: 'unknown-target', params: { to } })
    return
  }
  const loop = msg.kind === 'ack' ? null : checkLoop(from, to, content, now)
  if (loop) {
    failMessage(msg.id, loop)
    return
  }

  msg.remote = 'outbound'
  // The target's queue lives in another window, so nothing local explains this
  // row's `queued` — say so rather than leaving it looking stuck.
  msg.hold = { key: 'remote-ack' }
  const msgKey = `${fromPaneId}:${msg.id}`
  // The one name this message has on both machines; see AgentMessage.correlationId.
  msg.correlationId = msgKey
  remoteOutbound.set(msgKey, { id: msg.id, sentAt: now })
  // The receiving window renders its envelope with this same key, so a reply
  // that echoes it back lands on this row.
  correlations.set(msgKey, { id: msg.id, sentAt: now })

  void (async () => {
    try {
      const result = await routeRemote({
        fromPaneId, fromName: from, to, content, msgKey, replyTo, ...(openTarget ? { openTarget } : {}),
        ...(evenIfRunning ? { evenIfRunning } : {}),
      })
      if (!result.ok) {
        remoteOutbound.delete(msgKey)
        failMessage(msg.id, routeFailureReason(result, to))
        return
      }
      msg.remoteWorkspace = result.targetWorkspacePath
      stampAgents(msg, undefined, result.targetAgentKey)
      // Only the relay to another device answers without knowing the CLI.
      Object.assign(remoteOutbound.get(msgKey) ?? {}, { away: result.targetAgentKey === '' })
      repersist(msg)
    } catch (err) {
      remoteOutbound.delete(msgKey)
      failMessage(msg.id, {
        key: 'route-error',
        params: { error: err instanceof Error ? err.message : String(err) },
      })
    }
  })()
}

/** Workspace fields of an inbound row: the sender's workspace when the message
 *  crossed one, the sameWorkspace marker when the backend says it did not. */
function inboundScope(args: {
  remoteWorkspace?: string
  crossWorkspace?: boolean
}): Pick<AgentMessage, 'remoteWorkspace' | 'sameWorkspace'> {
  return args.crossWorkspace === false ? { sameWorkspace: true } : { remoteWorkspace: args.remoteWorkspace }
}

/**
 * Accept a cross-workspace message addressed to a pane in THIS window. Returns
 * false when the target is not ours, which is how each window filters the
 * broadcast. Delivery then runs through the ordinary queue, so the idle gate,
 * FIFO order and injection verification are unchanged — except that a
 * person's own message takes the user lane (enqueueUserLane).
 */
function acceptRemoteMessage(args: {
  msgKey: string
  targetPaneId: string
  fromDisplay: string
  /** The sending pane, when a pane sent it. */
  fromPaneId?: string
  content: string
  remoteWorkspace?: string
  /** The sending pane's CLI vendor, as reported by the backend registry. */
  fromAgent?: string
  /** Run the ping-pong loop guard here — set for senders that did not pass
   *  through sendMessage (the MCP tools), which would otherwise have no loop
   *  guard at all. The wire name predates the guard. */
  rateLimit?: boolean
  /** Correlation id the sender echoed back when this message is a reply to one
   *  this window sent. Unknown ids leave the row unlinked. */
  replyTo?: string
  /** Only ever 'ack', and only from the MCP cli_send tool: the message is
   *  logged here and never injected. Absent for every other sender. */
  kind?: 'ack'
  /** From a chat channel or a remote device: fence the body as external
   *  content (see isExternalDelivery / renderEnvelope). */
  external?: boolean
  /** From a sender no MSG block can reach (see hasReplyRoute): the envelope
   *  asks for the answer in the final output instead. */
  noReplyRoute?: boolean
  /** cli_send submit: false to a plain terminal: typed without Enter. */
  prefill?: boolean
  /** How long the backend held a terminal's message before this window got it;
   *  it counts toward the time a command may wait. */
  heldMs?: number
  /** The backend's cross_workspace flag. Only an explicit false marks the row
   *  sameWorkspace; absent keeps the cross-workspace badge. */
  crossWorkspace?: boolean
  /** A person's own message (a chat channel): queued in the user lane, ahead
   *  of every agent message — see enqueueUserLane. */
  userInput?: boolean
  /** A user-command receipt for this message (the user's own words from a
   *  chat): shown in the envelope for the agent to pass back. */
  receipt?: string
}): boolean {
  if (!deps) return false
  const localName = nameByPane.get(args.targetPaneId)
  if (!localName) return false
  // Checked after the ownership test so a window that does not own the target
  // never records the key — the owning window still has to accept it.
  if (acceptedMsgKeys.has(args.msgKey)) return false
  acceptedMsgKeys.add(args.msgKey)
  if (acceptedMsgKeys.size > ACCEPTED_MSG_KEYS_CAP) {
    const oldest = acceptedMsgKeys.values().next().value
    if (oldest !== undefined) acceptedMsgKeys.delete(oldest)
  }

  const loop = args.rateLimit && args.kind !== 'ack'
    ? checkLoop(args.fromDisplay, localName, args.content, deps.now())
    : null
  if (loop) {
    const rejected: AgentMessage = {
      ...nextMessageKeys(),
      from: args.fromDisplay,
      to: localName,
      content: args.content,
      status: 'failed',
      reason: loop,
      createdAt: deps.now(),
      remote: 'inbound',
      ...inboundScope(args),
      correlationId: args.msgKey,
    }
    stampAgents(rejected, args.fromAgent, agentByPane.get(args.targetPaneId))
    if (args.replyTo) linkReply(rejected, args.replyTo)
    pushLog(rejected)
    deps.reportDelivery?.(args.msgKey, false, loop)
    return true
  }

  const msg: AgentMessage = {
    ...nextMessageKeys(),
    from: args.fromDisplay,
    to: localName,
    content: args.content,
    status: 'queued',
    createdAt: deps.now() - (args.heldMs ?? 0),
    remote: 'inbound',
    ...inboundScope(args),
    // Set before the row is logged: this is the id the SENDER already knows the
    // message by, and it is what lets a recipient reading over MCP name the
    // same message its sender does.
    correlationId: args.msgKey,
  }
  const localSender = args.fromPaneId ? nameByPane.get(args.fromPaneId) : undefined
  if (localSender) msg.localSender = localSender
  if (args.kind === 'ack') msg.kind = 'ack'
  if (args.userInput && args.receipt) msg.own = true
  if (args.fromPaneId) msg.fromPaneId = args.fromPaneId
  msg.envelopeFlags = ['routed', args.external && 'external', args.noReplyRoute && 'no-reply-route']
    .filter(Boolean).join(' ')
  stampAgents(msg, args.fromAgent, agentByPane.get(args.targetPaneId))
  if (args.replyTo) linkReply(msg, args.replyTo)
  pushLog(msg)

  if (args.kind === 'ack') {
    // Settled here rather than enqueued: see markLoggedOnly. Reporting `ok:
    // true` is not optional — without it the sender's cli_check_message sits on
    // `queued` until it reads as stale two minutes later.
    markLoggedOnly(msg)
    deps.reportDelivery?.(args.msgKey, true, ACK_REASON)
    return true
  }

  const q = queues.get(args.targetPaneId) ?? []
  if (repeatsOpening(q, msg)) {
    deps.reportDelivery?.(args.msgKey, false, OPENING_WAITS_REASON)
    return true
  }
  const toTerminal = agentByPane.get(args.targetPaneId) === TERMINAL_AGENT_KEY
  if (toTerminal && args.external) {
    failMessage(msg.id, TERMINAL_EXTERNAL_REASON)
    deps.reportDelivery?.(args.msgKey, false, TERMINAL_EXTERNAL_REASON)
    return true
  }
  // The routing key is what the sending side already knows this message by, so
  // it is the correlation id the reply is asked to echo. A terminal gets the
  // bare content — see TERMINAL_AGENT_KEY.
  envelopes.set(
    msg.id,
    toTerminal
      ? args.content
      : renderEnvelope(args.fromDisplay, args.content, {
          correlationId: args.msgKey,
          external: args.external,
          noReplyRoute: args.noReplyRoute,
          ...(args.receipt ? { receipt: args.receipt } : {}),
        }),
  )
  if (toTerminal && args.prefill) prefills.add(msg.id)
  correlations.set(args.msgKey, { id: msg.id, sentAt: msg.createdAt })
  remoteInbound.set(msg.id, args.msgKey)
  if (args.userInput) enqueueUserLane(args.targetPaneId, q, msg.id)
  else q.push(msg.id)
  queues.set(args.targetPaneId, q)
  pump()
  // Behind one that is just going in, it gets no hold yet: say that it is here.
  if (msg.status === 'queued' && !msg.hold) reportHoldChange(msg, undefined)
  return true
}

/**
 * Queue a person's message in the user lane: behind the head when the head is
 * already going in (or reserved for a reader, or stays first), and behind the person's earlier
 * messages, but ahead of every agent message. The lane is always the front of
 * the queue, so agent messages keep appending at the tail in their own order.
 */
function enqueueUserLane(paneId: string, q: number[], id: number): void {
  let at = 0
  const head = q[0]
  if (head !== undefined && (delivering.has(paneId) || staysFirst.has(head) || isReadReserved(head) || findMessage(head)?.status !== 'queued'
    // An agent message let through after a burst keeps its turn (yieldToAgent).
    || ((userStreak.get(paneId) ?? 0) >= USER_LANE_BURST && !userLane.has(head) && !inUserTurn(paneId)))) {
    at = 1
  }
  while (at < q.length && userLane.has(q[at])) at++
  q.splice(at, 0, id)
  userLane.add(id)
}

/** `msg` went into the pane, from `at` on: whose turn it is now. */
function noteTurnOwner(paneId: string, msg: AgentMessage, at: number): void {
  if (msg.own) userTurns.set(paneId, { said: at, at, head: normalizeForMatch(msg.content).slice(0, TAIL_MATCH_LEN), taken: 0 })
  else userTurns.delete(paneId)
}

/** The pane's log shows an injected message, written at `at` (null: unknown or replayed). */
function noteUserTurnTaken(paneId: string, text: string, at: number | null): void {
  const turn = userTurns.get(paneId)
  if (turn && at !== null && at >= turn.said && normalizeForMatch(text).includes(turn.head)) Object.assign(turn, { at, taken: deps?.now() ?? at })
}

function inUserTurn(paneId: string): boolean {
  const turn = userTurns.get(paneId)
  const ends = deps?.turnEnds?.(paneId)
  if (!deps || !turn || !ends || deps.now() - turn.said >= USER_TURN_MAX_MS) return false
  // The turn before may be heard to end late: only the log's own times tell the two apart.
  if (turn.taken) return ends.stopped < turn.taken && ends.logged <= turn.at
  const ended = Math.max(ends.seen, ends.stopped)
  return ended <= turn.at || deps.now() - ended < UNTAKEN_MS
}

/** Bring what may go in during the person's turn to the head: their messages, and answers to what the pane sent since. */
function yieldToTurn(paneId: string, q: number[]): boolean {
  const i = q.findIndex((id) => userLane.has(id) || (!isReadReserved(id) && messages.value.some((o) => o.uid === findMessage(id)?.inReplyTo && o.fromPaneId === paneId && o.createdAt >= (userTurns.get(paneId)?.said ?? Infinity))))
  return i >= 0 && q.unshift(...q.splice(i, 1)) > 0
}

/** After USER_LANE_BURST user-lane messages in a row, bring the first agent
 *  message to the head so it goes in next. */
function yieldToAgent(paneId: string, q: number[]): void {
  if ((userStreak.get(paneId) ?? 0) < USER_LANE_BURST || !userLane.has(q[0])) return
  const i = q.findIndex((id) => !userLane.has(id))
  if (i > 0) q.unshift(...q.splice(i, 1))
}

/**
 * Log the SENDER's side of a message the backend routed without it passing
 * through sendMessage() — the MCP `cli_send` tool broadcasts `agent_msg.deliver`
 * straight out, so without this the sending window's log stays empty. Returns
 * true when this window owns the sender and a row was added.
 *
 * No envelope and no enqueue: the window owning the TARGET pane delivers.
 */
function noteOutboundMessage(args: {
  msgKey: string
  fromPaneId: string
  /** Target pane, when the event names one. Used to skip the row when this
   *  window also owns the target — acceptRemoteMessage logs that message. */
  targetPaneId?: string
  toDisplay: string
  /** The target pane's CLI vendor, as reported by the backend registry. */
  toAgent?: string
  content: string
  crossWorkspace: boolean
  remoteWorkspace?: string
}): boolean {
  if (!deps) return false
  const fromName = nameByPane.get(args.fromPaneId)
  if (!fromName) return false
  // The local sendMessage → agent_msg.route path already logged this message in
  // dispatchRemote under the same msgKey, and its broadcast comes back here too.
  if (remoteOutbound.has(args.msgKey)) return false
  // Sender and target both live in this window: the inbound row already shows
  // the message and owns its real delivery status, so an outbound row would
  // duplicate one message in one log.
  if (args.targetPaneId && nameByPane.has(args.targetPaneId)) return false

  const now = deps.now()
  const msg: AgentMessage = {
    ...nextMessageKeys(),
    from: fromName,
    fromPaneId: args.fromPaneId,
    to: args.toDisplay,
    content: args.content,
    status: 'queued',
    createdAt: now,
    correlationId: args.msgKey,
  }
  // `remote` means "crossed a workspace boundary" — a same-workspace MCP send
  // must not get the cross-workspace badge.
  if (args.crossWorkspace) {
    msg.remote = 'outbound'
    msg.remoteWorkspace = args.remoteWorkspace
  }
  msg.hold = { key: 'remote-ack' }
  stampAgents(msg, agentByPane.get(args.fromPaneId), args.toAgent)
  pushLog(msg)
  // Hook the row into the ordinary outbound lifecycle: resolveRemoteDelivery()
  // flips it to delivered/failed, expireStaleRemotes() is the backstop.
  remoteOutbound.set(args.msgKey, { id: msg.id, sentAt: now })
  // The receiving window renders its envelope with this key, so a reply echoing
  // it back links to this row — same as a send through dispatchRemote.
  correlations.set(args.msgKey, { id: msg.id, sentAt: now })
  return true
}

/** Apply a delivery report to this window's outbound log entry (no-op when the
 *  report belongs to another window). Returns whether this window logged that
 *  message as sent, settled already or not. */
function resolveRemoteDelivery(
  msgKey: string,
  ok: boolean,
  reason: string,
  /** Set when a cli_send was lost: the pane that sent it. It is told here when
   *  no outbound row of this window does that. */
  lost?: { senderPaneId: string; target: string; excerpt: string },
): boolean {
  // Settled by whichever window: putting it back here would deliver it as well.
  // no-report settles nothing: the sender only stopped waiting, and the pane
  // still gets it when it comes back.
  if (ok || decodeReason(reason)?.key !== NO_REPORT_REASON.key) {
    for (const id of [...revivable.keys()]) {
      if (findMessage(id)?.correlationId === msgKey) revivable.delete(id)
    }
  }
  const lateId = unconfirmedOutbound.get(msgKey)
  if (lateId !== undefined) {
    const lateKey = ok ? undefined : decodeReason(reason)?.key
    if (lateKey === NO_REPORT_REASON.key) return true
    const late = findMessage(lateId)
    if (lateKey === UNCONFIRMED_REASON.key) {
      if (late) markUnconfirmed(late)
      return true
    }
    // The receiving window said unconfirmed earlier, or nothing; now it reports.
    unconfirmedOutbound.delete(msgKey)
    if (ok && late?.reason?.key === UNCONFIRMED_REASON.key) clearUnconfirmed(late)
    else if (ok && late?.reason?.key === NO_REPORT_REASON.key) {
      late.status = 'delivered'
      late.deliveredAt = deps ? deps.now() : late.createdAt
      delete late.reason
      deps?.persistUpdate?.([{ uid: late.uid, status: 'delivered', delivered_at: late.deliveredAt, reason: '' }])
    }
    return true
  }
  const rec = remoteOutbound.get(msgKey)
  if (rec === undefined) {
    const why = decodeReason(reason)
    if (lost && why && nameByPane.has(lost.senderPaneId)) {
      noteLostMessage(lost.senderPaneId,
        renderFailureNotice(lost.target, reasonToEnglish(why.key, why.params), lost.excerpt))
    }
    return false
  }
  remoteOutbound.delete(msgKey)
  const msg = findMessage(rec.id)
  if (!msg) return true
  const verdict = ok ? undefined : decodeReason(reason)
  if (verdict?.key === UNCONFIRMED_REASON.key) {
    markUnconfirmed(msg)
    unconfirmedOutbound.set(msgKey, rec.id)
    if (verdict.params?.cutOff) notifySenderOfFailure(msg)
    return true
  }
  if (ok) {
    msg.status = 'delivered'
    msg.deliveredAt = deps ? deps.now() : msg.createdAt
    delete msg.hold
    if (reason === 'delivered-while-busy') msg.deliveredWhileBusy = true
    deps?.persistUpdate?.([{ uid: msg.uid, status: 'delivered', delivered_at: msg.deliveredAt }])
  } else {
    const decoded = decodeReason(reason) ?? { key: 'delivery-failed' }
    // The message was called off before it went in — either this window asked,
    // or the receiving one dropped it from its own panel. Withdrawn, not failed:
    // nothing went wrong, so the sending pane gets no failure notice.
    if (decoded.key === CANCELLED_REASON.key) markCancelled(msg)
    else failMessage(rec.id, decoded)
    if (decoded.key === NO_REPORT_REASON.key) unconfirmedOutbound.set(msgKey, rec.id)
  }
  return true
}

/** Tell a pane here that its message was lost, when this window has no row for
 *  it to fail: sent to a pane of the same window, or before a reload. */
function notifyUndelivered(paneId: string, to: string, excerpt: string): void {
  const name = nameByPane.get(paneId)
  if (!name) return
  const reason = reasonToEnglish(NO_REPORT_REASON.key, NO_REPORT_REASON.params)
  sendMessage(NOTICE_SENDER, name, renderFailureNotice(to, reason, excerpt), { kind: 'notice' })
}

/** Ask the backend about outbound messages whose target window has not reported
 *  back. Nothing is decided here: this window cannot tell a message that waits
 *  for its pane from one that was lost. The backend can, and settles its own
 *  status for the MCP `cli_check_message` tool in the same step; the row follows
 *  the `agent_msg.delivery_result` broadcast. No answer leaves it waiting.
 *  A message to another device is the exception: nothing here knows more about
 *  it, so it fails on its age. */
function expireStaleRemotes(now: number): void {
  for (const [msgKey, rec] of remoteOutbound) {
    const late = now - rec.sentAt >= REMOTE_LATE_MS
    if (rec.away && late) {
      resolveRemoteDelivery(msgKey, false, encodeReason(NO_REPORT_REASON))
      deps?.reportDelivery?.(msgKey, false, NO_REPORT_REASON)
    }
    if (rec.away || now - (rec.askedAt ?? rec.sentAt) < (late ? 60_000 : REMOTE_ACK_TIMEOUT_MS)) continue
    rec.askedAt = now
    // A cli_send row starts at the broadcast, which another window may have had
    // sooner; its key is never reused, so a day of margin is safe.
    deps?.askDelivery?.(msgKey, msgKey.includes(':mcp:') ? rec.sentAt - 24 * 3_600_000 : rec.sentAt)
  }
}

/** Another window still holds these: no need to ask about the ones sent from here yet. */
function noteStillHeld(msgKeys: string[]): void {
  for (const rec of msgKeys.map((key) => remoteOutbound.get(key))) if (rec && deps) rec.askedAt = deps.now()
}

/** Drop correlation ids old enough that no reply is still coming, so the table
 *  stays bounded over a long session. */
function expireCorrelations(now: number): void {
  for (const [corrId, rec] of [...correlations]) {
    if (now - rec.sentAt >= CORRELATION_TTL_MS) correlations.delete(corrId)
  }
}

/**
 * Broadcast: fan `content` out to every registered pane except `from`, each as
 * an ordinary single-target message (so the loop guard, the queue, the idle
 * gate and the delivery log all apply per recipient). Returns one log entry per
 * recipient; empty when there is no one else to send to.
 */
/** @param opts.only  Optional per-pane filter on the recipients.
 *
 *  The registry knows a pane's name and agent, not its workspace, and one
 *  window can now hold several — so the caller, which does know, decides who
 *  counts as "everyone here". Without it the recipients are every registered
 *  pane, exactly as before. */
function sendBroadcast(
  from: string,
  content: string,
  opts: SendOptions & { only?: (paneId: string) => boolean } = {},
): AgentMessage[] {
  // Never a terminal: a broadcast is prose for agents, and a shell would run it.
  const targets = [...paneByName.entries()]
    .filter(([name, paneId]) =>
      name !== from &&
      agentByPane.get(paneId) !== TERMINAL_AGENT_KEY &&
      (!opts.only || opts.only(paneId)))
    .map(([name]) => name)
  return targets.map((to) => sendMessage(from, to, content, opts))
}

/**
 * Try to deliver queue heads. Safe to call often (interval + turn events);
 * per-pane in-flight guard makes it re-entrant.
 */
function pump(): void {
  if (!deps) return
  // Runs even while paused: pausing stops local injection, it does not make a
  // dead target window start answering.
  const now = deps.now()
  expireStaleRemotes(now)
  if (now - stillHeldSaidAt >= STILL_HELD_EVERY_MS) reportStillHeld()
  expireCorrelations(now)
  // Before the pause check, like the other two: a paused window still has to
  // stop a pane going deaf, and a released reservation only goes back to
  // waiting — it delivers nothing.
  expireReadReservations(now)
  settleUnclaimedRestored()
  flushLostNotices(now)
  syncQueuedCounts()
  if (paused.value) {
    for (const q of queues.values()) annotateHold(q, 'paused')
    return
  }
  // After the pause check, not before: while delivery is paused everything is
  // held on purpose, and the notice itself would be stuck in the same queue.
  expireStaleTerminalMessages(now)
  failExitedPaneQueues()
  notifyStaleHolds(now)
  for (const paneId of queues.keys()) void pumpPane(paneId)
}

/** Fail every message that has sat queued for a plain terminal past
 *  STALE_HOLD_MS — see TERMINAL_STALE_REASON. Only queued rows: one already
 *  being typed is past the point of taking back. */
function expireStaleTerminalMessages(now: number): void {
  for (const [paneId, q] of queues) {
    if (agentByPane.get(paneId) !== TERMINAL_AGENT_KEY) continue
    for (const id of [...q]) {
      const m = findMessage(id)
      if (!m || m.status !== 'queued' || now - m.createdAt < STALE_HOLD_MS) continue
      q.splice(q.indexOf(id), 1)
      failMessage(id, TERMINAL_STALE_REASON)
      ackInbound(id, false, TERMINAL_STALE_REASON)
    }
  }
}

/** Fail what is queued for a pane whose CLI has exited — see
 *  MessagingDeps.paneExited. Only queued rows: a head already being typed or
 *  reserved by a reader finishes on its own path. */
function failExitedPaneQueues(): void {
  if (!deps) return
  for (const [paneId, q] of queues) {
    if (ending.has(paneId)) continue
    const reason = deps.startDeclined?.(paneId) ? START_DECLINED_REASON
      : deps.paneExited?.(paneId) ? PANE_EXITED_REASON : null
    if (!reason) continue
    for (const id of [...q]) {
      const m = findMessage(id)
      if (!m || m.status !== 'queued' || isReadReserved(id)) continue
      q.splice(q.indexOf(id), 1)
      const lost = reason === PANE_EXITED_REASON && !pushLost.has(id)
      failMessage(id, reason)
      if (lost) tellOpeningLost(paneId, id)
      ackInbound(id, false, reason)
    }
  }
}

/** How many messages are still waiting to reach this pane.
 *
 *  Exposed for the idle-reclaim decision, which has to know the pane is owed
 *  something before it ends the CLI: unregisterPane fails the whole queue as
 *  'pane-closed' and tells each sender so, and there is no re-queue on the way
 *  back. Counting is the only read — the queue itself stays private. */
function queuedCountFor(paneId: string): number {
  return queues.get(paneId)?.length ?? 0
}

/** Whether `text` is still to be typed into this pane from its queue, as it is
 *  or in the envelope of Navide's own messages. */
function stillQueued(paneId: string, text: string): boolean {
  const own = renderEnvelope(NOTICE_SENDER, text, { includeReplyHint: false })
  return (queues.get(paneId) ?? []).some((id) => [text, own].includes(envelopes.get(id) ?? ''))
}

/** Whether a pane sent another pane a message in the last half hour and has had
 *  none back from it. The log cannot tell a question from a closing report, so
 *  a pane that only reported counts too. */
function awaitingReply(paneId: string): boolean {
  const name = nameByPane.get(paneId)
  const heard = new Set<string | undefined>()
  for (let i = messages.value.length - 1; deps && name && i >= 0; i--) {
    const m = messages.value[i]
    if (deps.now() - m.createdAt >= AWAITING_REPLY_MS) return false
    if (m.kind || ['failed', 'cancelled'].includes(m.status) || m.toAgent === TERMINAL_AGENT_KEY || isChannelTarget(m.to)) continue
    // A routed row names its sender `<folder>/<pane>`.
    const ours = !m.remoteWorkspace || m.remoteWorkspace === workspaceByPane.get(paneId)
    if (m.to === name && m.remote !== 'outbound') heard.add(m.from.split('/').pop())
    else if ((m.from === name || (ours && m.from.endsWith(`/${name}`))) && !heard.has(m.to.split('/').pop())) return true
  }
  return false
}

/** When this pane and another last wrote to each other (no ack, notice, chat or client); null for never. */
function lastTalkAt(paneId: string): number | null {
  const name = nameByPane.get(paneId)
  let last: number | null = null
  for (const m of messages.value) {
    if (m.status !== 'delivered' || m.kind || isChannelTarget(m.from) || m.envelopeFlags?.includes('no-reply-route')) continue
    // A cli_send within this window names its sender by the full address.
    const sent = m.from === name || (!!m.sameWorkspace && m.from.endsWith(`/${name}`))
    if (sent || (m.to === name && m.remote !== 'outbound')) last = Math.max(last ?? 0, m.deliveredAt ?? m.createdAt)
  }
  return last
}

/** When the oldest message still queued for a pane was sent; null for none. */
function oldestQueuedAt(paneId: string): number | null {
  let oldest: number | null = null
  for (const id of queues.get(paneId) ?? []) {
    const at = findMessage(id)?.createdAt
    if (at !== undefined && (oldest === null || at < oldest)) oldest = at
  }
  return oldest
}

/** Refresh `queuedCounts`, replacing it only when a count moved so the pane
 *  headers do not re-render on every tick. */
function syncQueuedCounts(): void {
  const next: Record<string, number> = {}
  for (const [paneId, q] of queues) if (q.length) next[paneId] = q.length
  const prev = queuedCounts.value
  const keys = Object.keys(next)
  if (keys.length === Object.keys(prev).length && keys.every((k) => prev[k] === next[k])) return
  queuedCounts.value = next
}

async function pumpPane(paneId: string): Promise<void> {
  if (!deps || paused.value) return
  const q = queues.get(paneId)
  if (!q || q.length === 0) return
  // Mid-injection: the head has no hold and the rest already carry their
  // positions from the call that let the head through.
  if (delivering.has(paneId) || ending.has(paneId)) return
  // The head is reserved for a recipient reading it itself; typing it in as
  // well would hand the same instruction over twice. FIFO means nothing behind
  // it can go out first either, so the whole pane waits — bounded by
  // expireReadReservations().
  if (isReadReserved(q[0])) return
  if (!inUserTurn(paneId)) yieldToAgent(paneId, q)
  else if (!yieldToTurn(paneId, q)) return annotateHold(q, 'mid-turn')
  const agentHold = sentByPane(findMessage(q[0])) ? deps.agentHoldKey?.(paneId) ?? null : null
  if (agentHold) {
    const next = q.findIndex((id) => !isReadReserved(id) && !sentByPane(findMessage(id)))
    if (next < 0) return annotateHold(q, agentHold)
    q.unshift(...q.splice(next, 1))
  }
  // A push channel answers to its own gates, which the caller has already
  // applied — so a pane it accepts needs no second opinion from the typed
  // path's gate, which is exactly what makes a message reach a pane someone is
  // typing in.
  const push = deps.pushTarget?.(paneId) ?? null
  if (!push && !deps.isPaneIdle(paneId)) {
    annotateHold(q, deps.idleHoldKey?.(paneId) ?? 'busy')
    return
  }
  annotateHold(q, null)

  const id = q[0]
  const msg = findMessage(id)
  const envelope = envelopes.get(id)
  if (!msg || !envelope) {
    q.shift()
    ackInbound(id, false, { key: 'dropped' })
    return
  }
  const refusal = push ? null : deps.refuseDelivery?.(paneId, envelope) ?? null
  if (refusal) {
    q.shift()
    failMessage(id, refusal)
    ackInbound(id, false, refusal)
    return
  }
  delivering.add(paneId)
  const startedAt = deps.now()
  // Counts only while an agent message waits: a burst with none behind it
  // owes nobody a turn.
  if (userLane.has(id) && q.some((x) => !userLane.has(x))) userStreak.set(paneId, (userStreak.get(paneId) ?? 0) + 1)
  else userStreak.delete(paneId)
  msg.status = 'delivering'
  typedLast.set(paneId, id)
  deps.persistUpdate?.([{ uid: msg.uid, status: 'delivering' }])
  let ackOk = false
  let ackReason: MessageReason | null = null
  let requeued = false
  try {
    const ok = await deliverOnce(paneId, msg, envelope, push, () => cancelRequested.has(id))
    const stuck = ok === 'unclear'
      && (pushUnclearCount.get(id) ?? 0) + 1 >= PUSH_UNCLEAR_LIMIT
    if (msg.reason?.key === UNCONFIRMED_REASON.key) {
      // Settled by parkQueue: the CLI ended while this was going in.
    } else if (ok === false && ending.has(paneId) && !cancelRequested.has(id)) {
      ackReason = settleUnsure(msg)
    } else if (typeof ok === 'object' && ok !== null && 'timedOut' in ok) {
      // A stalled backend, not a pane that refused it: the chunks are tagged,
      // so a late write and a retry cannot both land. Back to the head of the
      // queue a bounded number of times, then the sender hears it timed out —
      // not the generic inject-failed, which reads as the CLI ignoring it.
      const timeouts = (injectTimeoutCount.get(id) ?? 0) + 1
      if (timeouts >= INJECT_TIMEOUT_RETRY_LIMIT) {
        ackReason = { key: 'inject-timeout' }
        failMessage(id, ackReason)
      } else {
        injectTimeoutCount.set(id, timeouts)
        requeued = true
        msg.status = 'queued'
        deps.persistUpdate?.([{ uid: msg.uid, status: 'queued' }])
      }
    } else if (typeof ok === 'object' && ok !== null && 'unconfirmed' in ok) {
      markUnconfirmed(msg)
      envelopes.delete(id)
      unconfirmedDeliveries.set(id, { paneId, msgKey: remoteInbound.get(id) })
      ackReason = UNCONFIRMED_REASON
    } else if (typeof ok === 'object' && ok !== null) {
      ackReason = ok.failed
      failMessage(id, ackReason)
    } else if (stuck) {
      // The composer would not clear after PUSH_UNCLEAR_LIMIT pushes: the
      // message is never getting through this way, and re-queuing it again
      // would only park the pane's whole queue behind it. Fail it so the
      // sender hears about it.
      ackReason = { key: 'push-stuck' }
      failMessage(id, ackReason)
    } else if (ok === null || ok === 'unclear') {
      // Pushed and it did not land, and typing it in now is not an option —
      // either the channel may still be holding the text, or the typed path's
      // own gate is shut because the push was chosen for a pane someone is
      // typing in. Put the message back at the head of its queue with nothing
      // spent: the next pump sends it whichever way is open then.
      if (ok === 'unclear') pushUnclearCount.set(id, (pushUnclearCount.get(id) ?? 0) + 1)
      requeued = true
      msg.status = 'queued'
      delete msg.route
      deps.persistUpdate?.([{ uid: msg.uid, status: 'queued' }])
    } else if (ok) {
      noteTurnOwner(paneId, msg, startedAt)
      if (userLane.has(id)) deps.personDelivered?.(paneId, startedAt)
      msg.status = 'delivered'
      msg.deliveredAt = deps.now()
      deps.persistUpdate?.([{ uid: msg.uid, status: 'delivered', delivered_at: msg.deliveredAt }])
      envelopes.delete(id)
      ackOk = true
    } else if (cancelRequested.has(id)) {
      ackReason = CANCELLED_REASON
      markCancelled(msg)
    } else if (msg.status !== 'delivering') {
      // Settled from outside while the injection was still waiting on the
      // pane — unregisterPane failed the whole queue as the pane closed, and
      // told the sender. A second verdict here would tell it twice.
    } else {
      ackReason = { key: 'inject-failed' }
      failMessage(id, ackReason)
    }
  } catch (err) {
    ackReason = {
      key: 'inject-error',
      params: { error: err instanceof Error ? err.message : String(err) },
    }
    if (ending.has(paneId)) ackReason = settleUnsure(msg)
    else failMessage(id, ackReason)
  } finally {
    delivering.delete(paneId)
    cancelRequested.delete(id)
    if (!requeued) {
      q.shift()
      prefills.delete(id)
      staysFirst.delete(id)
      pushUnclearCount.delete(id)
      pushLost.delete(id)
      injectTimeoutCount.delete(id)
      ackInbound(id, ackOk, ackReason)
      // In, as far as anyone can tell (markUnconfirmed counts, as it does for a task typed at once).
      if (isOpening(msg) && msg.status === 'delivered') deps?.openingDelivered?.(paneId, msg.from)
    }
  }
}

/**
 * One delivery attempt for the head of a pane's queue.
 *
 * Returns true when the message reached the pane, false when it demonstrably
 * did not, and null or 'unclear' when a push failed and typing it in now would
 * be wrong — the caller puts the message back rather than choosing between
 * losing it and writing it into a pane that cannot take it.
 *
 * Two separate reasons to hold off, and both have to be checked. The channel
 * may still be holding the text ('unclear'), in which case typing would submit
 * the envelope twice over — passed through by name so the caller can count how
 * often the same message hits it. And the push may have been chosen precisely
 * because the typed path's gate was shut — someone is typing in the pane — so
 * the fallback is re-gated rather than assumed (null).
 */
async function deliverOnce(
  paneId: string,
  msg: AgentMessage,
  envelope: string,
  push: { kind: string } | null,
  shouldAbort: () => boolean,
): Promise<boolean | null | 'unclear' | { failed: MessageReason } | { unconfirmed: true } | { timedOut: true }> {
  if (!deps) return false
  const lost = pushLost.get(msg.id)
  if (lost && deps.now() - lost.since > PUSH_LOST_WINDOW_MS) {
    // Too late to ask how it went, and pushing or typing it now could deliver
    // it twice: it may well have gone in, so say so rather than resend it.
    pushLost.delete(msg.id)
    return { unconfirmed: true }
  }
  // A push whose answer was lost is asked about again whatever the channel
  // says now: only the backend knows whether the CLI took it.
  const via = lost ? { kind: lost.kind } : push
  if (via && deps.pushDeliver) {
    const pushId = lost?.pushId ?? `${msg.uid}#${++pushAttempts}`
    const since = lost?.since ?? deps.now()
    msg.route = `push:${via.kind}`
    const outcome = await deps.pushDeliver(paneId, envelope, pushId)
    if (outcome === 'lost') {
      pushLost.set(msg.id, { pushId, kind: via.kind, since })
      delete msg.route
      return null
    }
    pushLost.delete(msg.id)
    if (outcome === 'landed') return true
    delete msg.route
    if (outcome === 'unclear') return 'unclear'
    if (!deps.isPaneIdle(paneId)) return null
  }
  return prefills.has(msg.id)
    ? deps.deliver(paneId, envelope, shouldAbort, true)
    : sentByPane(msg) ? deps.deliver(paneId, envelope, shouldAbort, false, true) : deps.deliver(paneId, envelope, shouldAbort)
}

/**
 * Why the message being typed into `paneId` has not gone in yet — today only
 * `pty-blocked`, reported by the injection while the pane's PTY holds the
 * text unread. Same hold field and the same report to the backend as a queued
 * message's, so cli_check_message shows it the same way; `undefined` clears it
 * once the wait ends. No new status: the row stays `delivering`, which is what
 * it is.
 */
function setDeliveringHold(paneId: string, hold: MessageHold | undefined): void {
  const id = queues.get(paneId)?.[0]
  if (id === undefined || !delivering.has(paneId)) return
  const m = findMessage(id)
  if (!m || m.status !== 'delivering') return
  setHold(m, hold)
}

/** A `delivering` message the user may still withdraw: its pane has not read
 *  the text (see setDeliveringHold), so aborting the injection and clearing
 *  the composer leaves nothing behind. */
function withdrawable(m: AgentMessage): boolean {
  return m.status === 'delivering' && m.hold?.key === 'pty-blocked' && !cancelRequested.has(m.id)
}

/**
 * Reserve the next deliverable message for `paneId` and return its envelope,
 * for a caller that will hand it over WITHOUT injecting it — today that is a
 * claude pane's Stop hook, which passes the text to the agent as its next
 * instruction (see the backend's `hook_drain`).
 *
 * The gates that still apply are the ones about whether the message may go out
 * at all: the global pause, a person's STOP that still holds the pane until
 * they type (a message handed over here wakes the agent just the same), and
 * the per-pane in-flight guard (a message being
 * typed into the pane right now must finish before another one starts). The
 * loop guard needs no check here — it runs when a message is sent, so anything
 * already queued has passed it.
 *
 * The gates that do NOT apply are the ones about the input box: the idle gate
 * (the turn is ending, which is why we were asked) and the typing hold (nothing
 * is written to the pane, so a half-typed line cannot be submitted by this).
 *
 * Reserved, not consumed. The row stays at the head of its queue, marked
 * `delivering` with the pane held in-flight — the same state pumpPane keeps a
 * message in while its write is unconfirmed — until settleHookDrain() says
 * whether the hand-over landed. That is what makes a Stop hook that gave up
 * before its answer arrived cost nothing: the message is still exactly where
 * it was, for the ordinary typed path to pick up.
 */
function drainForHook(paneId: string): string | null {
  if (!deps || paused.value) return null
  if (delivering.has(paneId) || ending.has(paneId)) return null
  if (deps.stopHeld?.(paneId)) return null
  const q = queues.get(paneId)
  if (!q || q.length === 0) return null
  // Already promised to a recipient that asked for it; see pumpPane().
  if (isReadReserved(q[0])) return null
  // The turn ending may be the one before the person's message.
  if (inUserTurn(paneId) && !yieldToTurn(paneId, q)) return null
  const id = q[0]
  const msg = findMessage(id)
  const envelope = envelopes.get(id)
  if (!msg || !envelope) {
    q.shift()
    ackInbound(id, false, { key: 'dropped' })
    return null
  }
  delivering.add(paneId)
  msg.status = 'delivering'
  msg.route = 'hook'
  delete msg.hold
  deps.persistUpdate?.([{ uid: msg.uid, status: 'delivering' }])
  return envelope
}

/**
 * Close a drainForHook() reservation. `ok` means the envelope reached the Stop
 * hook that was waiting for it; anything else — the hook timed out first, the
 * socket failed — restores the message, because nothing was written anywhere
 * and no agent has seen it.
 *
 * A pane that closed in between has already failed everything it had queued
 * (see unregisterPane), so there is nothing left to settle.
 */
function settleHookDrain(paneId: string, ok: boolean): void {
  if (!deps) return
  delivering.delete(paneId)
  const q = queues.get(paneId)
  const id = q?.[0]
  if (!q || id === undefined) return
  const msg = findMessage(id)
  if (!msg || msg.status !== 'delivering' || msg.route !== 'hook') return
  if (!ok) {
    msg.status = 'queued'
    delete msg.route
    deps.persistUpdate?.([{ uid: msg.uid, status: 'queued' }])
    return
  }
  noteTurnOwner(paneId, msg, deps.now())
  q.shift()
  envelopes.delete(id)
  msg.status = 'delivered'
  msg.deliveredAt = deps.now()
  deps.persistUpdate?.([{ uid: msg.uid, status: 'delivered', delivered_at: msg.deliveredAt }])
  // Same report the injection path sends, so a cross-workspace sender's row
  // leaves `queued` whichever way its message actually arrived — and only once
  // it actually has.
  ackInbound(id, true, null)
}

// ── Recipient-initiated read ───────────────────────────────────────────────
/** What reserveIncoming() hands back: the message as its recipient needs to
 *  read it, which is the raw content and who sent it — not the envelope, which
 *  exists to be typed into a pane. */
export interface ReservedIncoming {
  uid: string
  from: string
  to: string
  content: string
  createdAt: number
  /** Set when the message crossed a workspace boundary. */
  remoteWorkspace?: string
}

/** Find a logged message by its persistence key.
 *
 *  `uid` is what the backend store and the MCP tools address a message by; the
 *  in-memory side maps are all keyed by the local `id`, so every uid-addressed
 *  entry point starts here. A linear scan of at most LOG_CAP (500) rows, called
 *  once per message a recipient asks for — an index would be state to keep
 *  correct through eviction, hydration and reload for no measurable gain. */
function findByUid(uid: string): AgentMessage | undefined {
  return messages.value.find((m) => m.uid === uid)
}

/** Whether a queue entry is reserved for a recipient that asked for it. The
 *  registry is the single source of truth, so a row cannot look reserved to one
 *  caller and free to another. */
function isReadReserved(id: number | undefined): boolean {
  return id !== undefined && readReserved.has(id)
}

/**
 * Reserve messages a recipient is about to read for itself, and return their
 * contents — today that is the `cli_read_incoming` MCP tool, where the agent a
 * message is addressed to pulls it instead of waiting for Navide to type it in.
 *
 * Reserved, not consumed — the same discipline as drainForHook(), for the same
 * reason and with sharper teeth. The answer travels back over `ui.invoke`: a
 * 15-second RPC that fails silently. If returning the text and dropping the row
 * were one indivisible act, a lost reply would turn a message that was still
 * going to be retried into a history row nobody will ever look at again, and
 * NEITHER side would find out — the recipient never saw it, and the sender was
 * already told it arrived. So each row stays exactly where it is in its queue,
 * marked `delivering` with `route: 'read'`, until settleIncomingRead() says
 * whether the hand-over landed.
 *
 * What stops it going out twice meanwhile: a reserved entry is skipped by
 * pumpPane() and drainForHook(), so nothing types it in behind the reader's
 * back. What stops it going out never: expireReadReservations(), because that
 * skip is otherwise permanent.
 *
 * Per message, not per pane. A recipient asks for the messages it can see, and
 * the head of its queue may be mid-injection at that moment — that one entry is
 * refused (the write is already happening; it is going to arrive by typing) and
 * the ones behind it are still perfectly reservable. Returns only the messages
 * actually reserved, so a caller that asked for four and gets three has been
 * told precisely which three it may report on.
 */
function reserveIncoming(paneId: string, uids: string[]): ReservedIncoming[] {
  if (!deps || paused.value || ending.has(paneId)) return []
  const now = deps.now()
  const taken: ReservedIncoming[] = []
  for (const uid of uids) {
    const msg = findByUid(uid)
    // Anything not still waiting in a queue is not the reader's to take: it is
    // already delivered, failed, cancelled, or reserved by an earlier call.
    if (!msg || msg.status !== 'queued') continue
    const loc = queuedLocation(msg.id)
    // Addressed to a different pane — a recipient reads its own mail only.
    if (!loc || loc.paneId !== paneId) continue
    if (heldInFlight(loc)) continue
    readReserved.set(msg.id, { paneId, reservedAt: now })
    msg.status = 'delivering'
    msg.route = 'read'
    delete msg.hold
    deps.persistUpdate?.([{ uid: msg.uid, status: 'delivering' }])
    taken.push({
      uid: msg.uid,
      from: msg.from,
      to: msg.to,
      content: msg.content,
      createdAt: msg.createdAt,
      remoteWorkspace: msg.remoteWorkspace,
    })
  }
  return taken
}

/**
 * Give a reservation back. The row returns to `queued` where it already is —
 * nothing was removed, so there is nothing to put back and no position to
 * restore. Costs nothing: no budget was spent reserving it, and the next pump
 * treats it as it would any other queued message.
 */
function releaseReservation(msg: AgentMessage): void {
  readReserved.delete(msg.id)
  msg.status = 'queued'
  delete msg.route
  deps?.persistUpdate?.([{ uid: msg.uid, status: 'queued' }])
}

/**
 * Close a reserveIncoming() reservation. `ok` means the contents reached the
 * agent that asked for them; anything else — the RPC timed out, the tool call
 * was abandoned, the socket failed — puts the messages back, because nothing
 * was written anywhere and no agent has seen them.
 *
 * Only the reservations this pane actually holds are settled, so a stale or
 * confused settle cannot consume somebody else's mail.
 */
function settleIncomingRead(paneId: string, uids: string[], ok: boolean): string[] {
  const settled: string[] = []
  if (!deps) return settled
  for (const uid of uids) {
    const msg = findByUid(uid)
    if (!msg) continue
    const rec = readReserved.get(msg.id)
    if (!rec || rec.paneId !== paneId) continue
    // unqueue() has the final say on removal, and it refuses a head another
    // hand-over is holding. Either way the message goes back rather than
    // vanishing — the only outcome this protocol will not produce.
    if (ok && unqueue(msg.id)) {
      readReserved.delete(msg.id)
      markRead(msg)
      settled.push(uid)
      continue
    }
    releaseReservation(msg)
  }
  return settled
}

/**
 * Hand back reservations old enough that no answer is still coming.
 *
 * The failure this exists for is not a lost message — an unsettled row never
 * left its queue. It is a pane that stops receiving: pumpPane() and
 * drainForHook() both step over a reserved head, so one reservation that is
 * never settled would end delivery to that pane silently and permanently. See
 * {@link READ_RESERVE_TIMEOUT_MS}.
 */
function expireReadReservations(now: number): void {
  for (const [id, rec] of [...readReserved]) {
    if (now - rec.reservedAt < READ_RESERVE_TIMEOUT_MS) continue
    const msg = findMessage(id)
    // The row is gone (log eviction) or was resolved by another path, such as
    // the pane closing and failing everything it had queued.
    if (!msg || msg.status !== 'delivering' || msg.route !== 'read') {
      readReserved.delete(id)
      continue
    }
    releaseReservation(msg)
  }
}

// ── Cancel ─────────────────────────────────────────────────────────────────
/** The queue a message is sitting in, or null when nothing local holds it —
 *  it was already taken, or its queue lives in another window. */
function queuedLocation(id: number): { paneId: string; q: number[]; index: number } | null {
  for (const [paneId, q] of queues) {
    const index = q.indexOf(id)
    if (index !== -1) return { paneId, q, index }
  }
  return null
}

/** Whether a queue entry is the one a hand-over in flight is holding.
 *
 *  Only the head can be mid-injection — pumpPane and drainForHook both hold
 *  `q[0]` and shift it when they are done — so that is the one entry a pane
 *  with an injection in flight must keep. Everything behind it is free.
 *
 *  Shared by unqueue() and reserveIncoming(), which need the same answer to
 *  different questions ("may I remove this?" / "may I reserve this?") and must
 *  not be able to disagree about it. */
/** A message is being typed into the pane right now (pumpPane or a hook drain
 *  holds it). Stopping the CLI then could lose it. */
function isDelivering(paneId: string): boolean {
  return delivering.has(paneId)
}

function heldInFlight(loc: { paneId: string; index: number }): boolean {
  return loc.index === 0 && delivering.has(loc.paneId)
}

/** Take a message out of its local queue, if it is still there to take.
 *
 *  Everything behind an in-flight head splices out safely, and the head being
 *  held stays exactly where it was. */
function unqueue(id: number): boolean {
  const loc = queuedLocation(id)
  if (!loc) return false
  if (heldInFlight(loc)) return false
  loc.q.splice(loc.index, 1)
  pushUnclearCount.delete(id)
  pushLost.delete(id)
  injectTimeoutCount.delete(id)
  return true
}

/** Mark a message withdrawn. Deliberately not failMessage(): the send was
 *  called off on purpose, so there is nothing to tell the sending pane about —
 *  a "delivery failed" notice injected into the pane that just cancelled would
 *  be the noise cancelling exists to avoid. */
function markCancelled(m: AgentMessage): void {
  m.status = 'cancelled'
  delete m.hold
  envelopes.delete(m.id)
  deps?.persistUpdate?.([{ uid: m.uid, status: 'cancelled' }])
}

/**
 * Mark a message the recipient took for itself. Same shape as markCancelled(),
 * opposite verdict — and the difference is the whole point.
 *
 * A cancelled message never reached anyone, so its sender is told `ok: false`
 * and lands on `failed`. A read message DID reach its agent: it asked for the
 * text and got it. Reporting that as a failure would show the sending pane a
 * delivery that did not happen, and an agent reading `failed` does the sensible
 * thing and sends the instruction again — which `cli_send` documents as the way
 * to get one job done twice. So this reports `ok: true` with {@link
 * READ_REASON}, which lands the sender's row on `delivered` exactly as an
 * injection would.
 *
 * Who actually hears it: only a sender in ANOTHER window. ackInbound() speaks
 * through `remoteInbound`, which is populated by acceptRemoteMessage() alone —
 * a message between two panes of this window has no `msg_key` and no separate
 * sender-side row (both sides read the one row this call updates), so there is
 * nobody to notify and nothing to notify them about. That is a known limit of
 * the local path, not something to fix here.
 */
function markRead(m: AgentMessage): void {
  m.status = 'delivered'
  m.deliveredAt = deps ? deps.now() : m.createdAt
  delete m.hold
  envelopes.delete(m.id)
  // `route` is left as 'read' on purpose: like 'hook' it records how the row
  // got out. No `reason` is written onto the row — that field is what the log
  // panel renders for a FAILED message, and this one succeeded.
  deps?.persistUpdate?.([{ uid: m.uid, status: 'delivered', delivered_at: m.deliveredAt }])
  ackInbound(m.id, true, READ_REASON)
}

/**
 * Settle a message that is logged but never delivered.
 *
 * An 'ack' never enters a queue, so nothing downstream will ever settle it:
 * pumpPane cannot reach a message no queue holds, and the row would sit on
 * `queued` for good. Mirrors markRead() — the row succeeded, so no `reason` is
 * written onto it; `route` records how it got out, which here is that it
 * deliberately did not.
 *
 * `route` is not persisted, like 'hook' and 'read' before it: PersistedMessageUpdate
 * carries no such column, and a restored row has no delivery left to explain.
 */
function markLoggedOnly(m: AgentMessage): void {
  m.status = 'delivered'
  m.deliveredAt = deps ? deps.now() : m.createdAt
  m.route = 'ack'
  delete m.hold
  deps?.persistUpdate?.([{ uid: m.uid, status: 'delivered', delivered_at: m.deliveredAt }])
}

/** Settle a reply to a chat sender: handed to the channel, which posts it at the
 *  turn's end (or the whole turn text if that fails). Not persisted, like 'ack'. */
function markHandedToChannel(m: AgentMessage): void {
  m.status = 'delivered'
  m.deliveredAt = deps ? deps.now() : m.createdAt
  m.route = 'channel'
  delete m.hold
  deps?.persistUpdate?.([{ uid: m.uid, status: 'delivered', delivered_at: m.deliveredAt }])
}

/** The routing key an outbound cross-workspace message is known by, while it is
 *  still awaiting a report. */
function outboundKeyOf(id: number): string | null {
  for (const [msgKey, rec] of remoteOutbound) {
    if (rec.id === id) return msgKey
  }
  return null
}

/**
 * Withdraw a message that has not gone in yet. Returns false when it is too
 * late — anything already `delivering`, `delivered` or `failed` is beyond
 * recall, because the text is being (or has been) written into the pane.
 *
 * A message whose queue this window owns is dropped on the spot. One handed to
 * another window is only a request: that window owns the queue and decides, and
 * the answer arrives as an ordinary delivery report, so a message that went in
 * while the request was in flight stays `delivered` rather than being rewritten
 * as cancelled here.
 */
function cancelMessage(id: number): boolean {
  const m = findMessage(id)
  if (!m) return false
  if (withdrawable(m)) {
    // The injection settles it: pumpPane marks the row cancelled once the
    // abort has cleared the pane, so the composer is never reported empty
    // before it is.
    cancelRequested.add(id)
    return true
  }
  if (m.status !== 'queued') return false
  if (unqueue(id)) {
    markCancelled(m)
    // An inbound cross-workspace row's sender is still waiting on a verdict.
    ackInbound(id, false, CANCELLED_REASON)
    return true
  }
  const msgKey = outboundKeyOf(id)
  const request = deps?.requestRemoteCancel
  if (!msgKey || !request) return false
  setHold(m, { key: 'cancelling' })
  void (async () => {
    try {
      await request(msgKey)
    } catch {
      // The request never left. Put the row back to waiting rather than leaving
      // it claiming a cancellation nobody was asked for.
      if (m.status === 'queued') setHold(m, { key: 'remote-ack' })
    }
  })()
  return true
}

/**
 * Honor another window's cancel request for a message queued here. Returns
 * false when it is too late, which is why nothing is reported in that case:
 * the delivery that beat the request will report the real outcome itself.
 */
function cancelRemoteInbound(msgKey: string): boolean {
  for (const [id, workspace] of [...revivable]) {
    const m = findMessage(id)
    if (!m || m.correlationId !== msgKey) continue
    // Restored and not claimed yet: never revive it, here or anywhere.
    revivable.delete(id)
    if (!ownsRestored(m, workspace)) return false
    markCancelled(m)
    deps?.reportDelivery?.(msgKey, false, CANCELLED_REASON)
    return true
  }
  for (const [id, key] of remoteInbound) {
    if (key !== msgKey) continue
    const m = findMessage(id)
    if (m && withdrawable(m)) {
      cancelRequested.add(id)
      return true
    }
    if (!m || m.status !== 'queued' || !unqueue(id)) return false
    markCancelled(m)
    ackInbound(id, false, CANCELLED_REASON)
    return true
  }
  return false
}

// ── Pause / log ────────────────────────────────────────────────────────────
function pauseMessaging(): void {
  paused.value = true
  // Don't make the log wait for the next pump tick to explain itself.
  for (const q of queues.values()) annotateHold(q, 'paused')
}

/**
 * Re-send a finished entry as a brand-new message. Everything is re-validated
 * from scratch — target lookup, loop guard — so a retry can fail again for a
 * different reason, and it counts toward the loop guard like any other send,
 * which is what stops the button from being a loop hole.
 *
 * A retried cross-workspace message is logged as an ordinary send: the original
 * routing key was consumed when its failure was reported, and re-deriving the
 * route from `to` is exactly what sendMessage already does.
 *
 * A cancelled row is re-sendable for the same reason a failed one is: the text
 * never reached anyone, so sending it again delivers it once, not twice.
 *
 * `kind` is not carried over, and nothing reaches here that would need it to be:
 * the panel gives a 'notice' and an 'ack' row no Resend button, so neither can
 * be retried into an ordinary message.
 */
/** A restored row that went out again another way: never put back on the queue,
 *  by this window or after a restart. */
function settleRestored(uid: string): void {
  const m = messages.value.find((x) => x.uid === uid)
  if (m?.reason?.key !== HYDRATE_LOST_REASON.key) return
  revivable.delete(m.id)
  deps?.persistUpdate?.([{ uid, status: 'failed', reason: encodeReason(m.reason) }])
}

function retryMessage(id: number): AgentMessage | null {
  const m = findMessage(id)
  if (!m || (m.status !== 'failed' && m.status !== 'cancelled')) return null
  settleRestored(m.uid)
  // A person sending it to one pane again: a reclaimed pane is opened for it.
  return sendMessage(m.from, m.to, m.content, { openTarget: true, evenIfRunning: true })
}

function resumeMessaging(): void {
  paused.value = false
  pump()
}

const CLEAR_KEEP_STATUSES: MessageStatus[] = ['queued', 'delivering']

function clearMessageLog(): void {
  // Keep undelivered entries — they are still queued state, not just history.
  messages.value = messages.value.filter((m) => CLEAR_KEEP_STATUSES.includes(m.status))
  reindexMessages()
  deps?.persistClear?.(CLEAR_KEEP_STATUSES)
}

/** Land a row on `delivered` with the unconfirmed caveat. Not failMessage: no
 *  Resend in the panel, and no failure notice to the sender. */
function markUnconfirmed(m: AgentMessage): void {
  m.status = 'delivered'
  m.deliveredAt = deps ? deps.now() : m.createdAt
  m.reason = UNCONFIRMED_REASON
  delete m.hold
  deps?.persistUpdate?.([{
    uid: m.uid, status: 'delivered', delivered_at: m.deliveredAt, reason: encodeReason(UNCONFIRMED_REASON),
  }])
}

/** List a message an account switch did not send, or cannot tell to have been
 *  sent (lib/unreadReplies), unless the log has it already, in a row from `since`
 *  on: the same few words may well have gone out before that. A notice: it is in no
 *  queue, its sender is not told, and nothing sends it again, as its name may be
 *  another pane's by now. */
function logKeptReply(paneId: string, reply: { to: string; text: string; state: 'not-sent' | 'unconfirmed' }, since: number): void {
  const from = nameByPane.get(paneId)
  if (!deps || !from) return
  if (messages.value.some((m) => m.createdAt >= since && m.from === from && m.to === reply.to && m.content === reply.text && m.status !== 'cancelled')) return
  const row: AgentMessage = {
    ...nextMessageKeys(), from, to: reply.to, content: reply.text, createdAt: deps.now(),
    status: 'failed', kind: 'notice', reason: KEPT_BACK_REASONS[reply.state],
  }
  stampAgents(row, agentByPane.get(paneId))
  pushLog(row)
}

/** Messages a turn written `at` had, about to be sent after all: the rows that
 *  said they were kept back are withdrawn, not left for the user to pass on too.
 *  One row for each message sent, the oldest first. */
function withdrawKeptReplies(paneId: string, sent: readonly { target: string; content: string }[], at: number): void {
  const from = nameByPane.get(paneId)
  for (const s of sent) {
    const m = messages.value.find((row) => row.from === from && row.status === 'failed' && row.reason?.params?.kept === 1
      && row.createdAt >= at && s.target === row.to && s.content === row.content)
    if (!m) continue
    markCancelled(m)
    delete m.reason
    deps?.persistUpdate?.([{ uid: m.uid, reason: '' }])
  }
}

function clearUnconfirmed(m: AgentMessage): void {
  delete m.reason
  deps?.persistUpdate?.([{ uid: m.uid, reason: '' }])
}

/** Whether `text` is the message last typed into the pane, not shown by its CLI's log yet. */
function isTypedLast(paneId: string, text: string): boolean {
  const m = findMessage(typedLast.get(paneId) ?? -1)
  if (!m) return false
  const words = normalizeForMatch(m.content)
  return !!words && normalizeForMatch(text).includes(words.slice(0, 200))
    && (!m.correlationId || text.includes(m.correlationId))
}

/**
 * A user record from `paneId`'s CLI log — `text` is what the transcript reader
 * read back — confirms a delivery that went out unconfirmed, when it is that
 * message: its correlation id, or the start of its content, is in the record.
 * The row loses its caveat and the confirmation is reported to whoever is
 * waiting on the msgKey. Returns whether one was confirmed.
 */
function confirmDelivery(paneId: string, text: string): boolean {
  const record = normalizeForMatch(text)
  if (!record) return false
  if (isTypedLast(paneId, text)) typedLast.delete(paneId)
  for (const [id, entry] of unconfirmedDeliveries) {
    if (entry.paneId !== paneId) continue
    const m = findMessage(id)
    if (!m) { unconfirmedDeliveries.delete(id); continue }
    const head = normalizeForMatch(m.content).slice(0, TAIL_MATCH_LEN)
    const matches = (!!m.correlationId && text.includes(m.correlationId)) || (!!head && record.includes(head))
    if (!matches) continue
    unconfirmedDeliveries.delete(id)
    if (m.reason?.key === UNCONFIRMED_REASON.key) clearUnconfirmed(m)
    if (entry.msgKey !== undefined) deps?.reportDelivery?.(entry.msgKey, true, null)
    return true
  }
  return false
}

/** Test-only: wipe all singleton state. */
export function _resetMessagingForTest(): void {
  deps = null
  seq = 0
  bootUid = newBootUid()
  messages.value = []
  messageById.clear()
  toldLost.clear()
  paused.value = false
  nameByPane.clear()
  paneByName.clear()
  agentByPane.clear()
  workspaceByPane.clear()
  revivable.clear()
  passedOn.clear()
  heldUids.clear()
  revivableSince = 0
  lostNotices.clear()
  lostNoticesAt = 0
  queues.clear()
  delivering.clear()
  typedLast.clear()
  ending.clear()
  envelopes.clear()
  pairLoops.clear()
  backlogWarned.clear()
  queuedCounts.value = {}
  acceptedMsgKeys.clear()
  remoteOutbound.clear()
  remoteInbound.clear()
  stillHeldSaidAt = 0
  staysFirst.clear()
  unconfirmedDeliveries.clear()
  unconfirmedOutbound.clear()
  correlations.clear()
  readReserved.clear()
  userLane.clear()
  userStreak.clear()
  userTurns.clear()
  pushUnclearCount.clear()
  pushLost.clear()
  pushAttempts = 0
  injectTimeoutCount.clear()
  cancelRequested.clear()
}

export function useAgentMessaging() {
  return {
    messages: readonly(messages),
    paused: readonly(paused),
    queuedCounts: readonly(queuedCounts),
    configureMessaging,
    registerPane,
    renamePane,
    setDerivedName,
    unregisterPane,
    handOverQueue,
    passOnRestored,
    parkWhileEnding,
    handOverFailed,
    isDelivering,
    queuedCountFor,
    stillQueued,
    openingWaits,
    awaitingReply,
    lastTalkAt,
    oldestQueuedAt,
    nameOf,
    paneIdOf,
    suggestName,
    sendMessage,
    sendBroadcast,
    retryMessage,
    settleRestored,
    cancelMessage,
    cancelRemoteInbound,
    setDeliveringHold,
    acceptRemoteMessage,
    repeatHolds,
    noteOutboundMessage,
    logKeptReply,
    withdrawKeptReplies,
    resolveRemoteDelivery,
    reportStillHeld,
    noteStillHeld,
    notifyUndelivered,
    confirmDelivery,
    isTypedLast,
    noteUserTurnTaken,
    drainForHook,
    settleHookDrain,
    findByUid,
    reserveIncoming,
    settleIncomingRead,
    pump,
    pauseMessaging,
    resumeMessaging,
    clearMessageLog,
    hydrateLog,
  }
}
