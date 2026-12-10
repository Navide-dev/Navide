// The pure part of an ACP pane: how the backend's acp.* events map onto the
// statuses the rest of the app already speaks, and the transcript the pane
// shows in place of a terminal screen. AcpPane.vue / useAcpSession hold the
// state; App.vue reaches it only through lib/acpHost.ts.

import type { DisplayStatus, TerminalStatus } from '@navide/terminal'

/** acp_sessions' states, plus 'none' before acp.create has answered and
 *  'failed' when it was refused. */
export type AcpState = 'none' | 'starting' | 'idle' | 'running' | 'cancelling' | 'exited' | 'failed'

/** The badge word. 'cancelling' is still busy, so it reads 'running'
 *  (decided 2026-10-23: no new status value). A pending permission request
 *  parks the pane on the user: 'awaiting', for as long as it is open. */
export function acpDisplayStatus(state: AcpState, permissionsPending: number): DisplayStatus {
  if (state === 'exited') return 'exited'
  if (state === 'failed') return 'error'
  if (state === 'none' || state === 'starting') return 'starting'
  if (permissionsPending > 0) return 'awaiting'
  return state === 'idle' ? 'idle' : 'running'
}

/** The process-level status a terminal pane reports as `status`: 'running'
 *  for as long as the agent process is up, whether or not a turn runs. */
export function acpTerminalStatus(state: AcpState): TerminalStatus {
  if (state === 'exited') return 'exited'
  if (state === 'failed') return 'error'
  if (state === 'none' || state === 'starting') return 'starting'
  return 'running'
}

/** App.vue's messaging hold for an ACP pane. The terminal pane's gate reads a
 *  PTY (resume repaint, composer echo, typing in the TUI) and on a pane with no
 *  PTY it would hold forever ('starting'); an ACP pane's own state is exact. */
export function acpMessagingHoldKey(status: DisplayStatus | undefined): string | null {
  if (status === 'idle') return null
  if (status === 'running') return 'mid-turn'
  if (status === 'starting' || status === undefined) return 'starting'
  return 'not-ready'
}

export type TranscriptRole = 'user' | 'agent' | 'thought' | 'tool' | 'notice'

export interface TranscriptEntry {
  role: TranscriptRole
  /** The entry's text, split into parts for rendering only — never truncated:
   *  every character of every chunk is kept. A chunk joins the last part
   *  while the two fit in ACP_PART_MAX, else it starts a new part whole
   *  (whatever its length). A long reply then grows by appending nodes; it
   *  never rewrites one ever-longer string (and its DOM text node) per chunk.
   *  A tool call has one part, its title. */
  parts: string[]
  /** A tool call's id, so its later updates land on the same entry. */
  toolCallId?: string
  status?: string
  /** A prompt that did not plainly go through. 'unsent': refused, the agent
   *  does not have it. 'unconfirmed': the reply was lost (timeout, socket
   *  closed after sending), so the agent may have it. Never shown as sent. */
  delivery?: 'unsent' | 'unconfirmed'
}

/** How long a transcript part may grow by joining chunks before the next
 *  chunk starts a new one. A split, not a cap: no text is ever cut or dropped. */
export const ACP_PART_MAX = 2048

/** One entry's whole text. */
export function entryText(entry: TranscriptEntry): string {
  return entry.parts.join('')
}

export interface PermissionOption {
  optionId: string
  name: string
  kind: string
}

export interface PendingPermission {
  requestId: string
  title: string
  options: PermissionOption[]
}

/** Apply one session/update to the transcript. Consecutive chunks of the same
 *  role join one entry; a tool call is one entry updated in place. Returns the
 *  number of characters of text added (for the pane's activity counter). */
export function applyAcpUpdate(entries: TranscriptEntry[], update: unknown): number {
  if (!update || typeof update !== 'object') return 0
  const u = update as Record<string, unknown>
  const kind = String(u.sessionUpdate ?? '')
  const chunkRole: Record<string, TranscriptRole> = {
    user_message_chunk: 'user',
    agent_message_chunk: 'agent',
    agent_thought_chunk: 'thought',
  }
  if (kind in chunkRole) {
    const text = contentText(u.content)
    if (!text) return 0
    const role = chunkRole[kind]
    const last = entries[entries.length - 1]
    if (last && last.role === role && !last.toolCallId && !last.delivery) {
      const tail = last.parts.length - 1
      if (last.parts[tail].length + text.length <= ACP_PART_MAX) last.parts[tail] += text
      else last.parts.push(text)
    } else {
      entries.push({ role, parts: [text] })
    }
    return text.length
  }
  if (kind === 'tool_call' || kind === 'tool_call_update') {
    const id = String(u.toolCallId ?? '')
    const title = typeof u.title === 'string' ? u.title : ''
    const status = typeof u.status === 'string' ? u.status : undefined
    const existing = id ? entries.find((e) => e.toolCallId === id) : undefined
    if (existing) {
      if (title) existing.parts.splice(0, existing.parts.length, title)
      if (status) existing.status = status
      return 0
    }
    entries.push({ role: 'tool', parts: [title || id], toolCallId: id || undefined, status })
    return (title || id).length
  }
  return 0
}

/** The pane's text in reading order, for everything that reads a pane's
 *  "buffer" (context share, stage summaries, sentinel and question scans). */
export function transcriptText(entries: TranscriptEntry[]): string {
  return entries
    .filter((e) => e.role !== 'thought' && e.delivery !== 'unsent')
    .map((e) => (e.role === 'user' ? `> ${entryText(e)}` : entryText(e)))
    .join('\n')
}

export function permissionFromEvent(payload: Record<string, unknown>): PendingPermission | null {
  const requestId = typeof payload.request_id === 'string' ? payload.request_id : ''
  if (!requestId) return null
  const toolCall = (payload.toolCall ?? {}) as Record<string, unknown>
  const options = Array.isArray(payload.options) ? payload.options : []
  return {
    requestId,
    title: typeof toolCall.title === 'string' ? toolCall.title : '',
    options: options
      .filter((o): o is Record<string, unknown> => !!o && typeof o === 'object')
      .map((o) => ({ optionId: String(o.optionId ?? ''), name: String(o.name ?? o.optionId ?? ''), kind: String(o.kind ?? '') }))
      .filter((o) => o.optionId),
  }
}

function contentText(content: unknown): string {
  if (!content || typeof content !== 'object') return ''
  const c = content as Record<string, unknown>
  return c.type === 'text' && typeof c.text === 'string' ? c.text : ''
}

/** What a guarded call would do, in the words the pane uses for it. */
export type GuardTopic =
  | 'secret' | 'cloud' | 'system' | 'delete' | 'discard' | 'push' | 'publish'
  | 'run-download' | 'upload' | 'settings' | 'unclear' | 'risky'

// Most serious first: a call several rules caught is named by the first topic here.
const GUARD_TOPICS: readonly GuardTopic[] = [
  'secret', 'cloud', 'system', 'delete', 'discard', 'push', 'publish', 'run-download', 'upload', 'settings', 'unclear',
]

const GUARD_RULE_TOPIC: Record<string, GuardTopic> = {
  'credential-access': 'secret', 'credential-exfil': 'secret', 'credential-path-list': 'secret',
  'credential-pipe-upload': 'secret', 'dotenv-outside-workspace': 'secret', 'keychain-access': 'secret',
  'cloud-destroy': 'cloud',
  sudo: 'system', 'disk-write': 'system', 'disk-format': 'system', dd: 'system',
  'rm-root-or-home': 'delete', 'rm-workspace-root': 'delete', 'rm-outside-workspace': 'delete',
  'rm-recursive-in-workspace': 'delete', 'rm-file-outside-workspace': 'delete', 'rm-unresolved-target': 'delete',
  'git-reset-hard': 'discard', 'git-clean-force': 'discard',
  'git-push': 'push', 'git-push-force': 'push', 'git-force-push-protected': 'push',
  'package-publish': 'publish',
  'pipe-download-to-shell': 'run-download', 'download-then-exec': 'run-download', 'decode-and-exec': 'run-download',
  'http-upload-file': 'upload',
  'git-hooks-write': 'settings', 'ci-workflow-write': 'settings', 'agent-config-write': 'settings',
  'plugin-store-write': 'settings', 'mcp-registry-write': 'settings', 'mcp-process-kill': 'settings',
  'dynamic-command': 'unclear', eval: 'unclear', 'unbalanced-quotes': 'unclear', 'nesting-too-deep': 'unclear',
  'interpreter-inline-code': 'unclear', 'stdin-script': 'unclear', 'unknown-script': 'unclear',
  'dynamic-path': 'unclear', 'dynamic-path-read': 'unclear', 'dynamic-stdin-script': 'unclear',
  'heredoc-unparsed': 'unclear', 'untokenizable-shape': 'unclear', 'mcp-unknown-mode': 'unclear', 'too-long': 'unclear',
}

/** The topic of a guarded call (from the rules that decided it) and the one
 *  file it names, as a bare file name: the notice never shows a full path. */
export function guardNotice(rules: unknown, toolCall: unknown): { topic: GuardTopic; file: string } {
  const ids = Array.isArray(rules) ? rules.map(String) : []
  const found = new Set(ids.map((id) => GUARD_RULE_TOPIC[id]).filter(Boolean))
  const topic = GUARD_TOPICS.find((t) => found.has(t)) ?? 'risky'
  const call = toolCall && typeof toolCall === 'object' ? (toolCall as Record<string, unknown>) : {}
  const raw = call.rawInput && typeof call.rawInput === 'object' ? (call.rawInput as Record<string, unknown>) : {}
  const paths = [
    ...(Array.isArray(call.locations) ? call.locations : []).map((l) => (l as Record<string, unknown> | null)?.path),
    raw.file_path, raw.path,
  ].filter((p): p is string => typeof p === 'string' && p !== '')
  const unique = [...new Set(paths)]
  const file = unique.length === 1 ? (unique[0].split(/[\\/]/).pop() ?? '') : ''
  return { topic, file }
}
