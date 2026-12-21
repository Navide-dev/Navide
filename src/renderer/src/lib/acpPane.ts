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

export type TranscriptRole = 'user' | 'agent' | 'thought' | 'tool' | 'notice' | 'plan' | 'mode' | 'picked'

export type PlanStepStatus = 'pending' | 'in_progress' | 'completed'

/** One step of the agent's plan (ACP `plan` update). */
export interface PlanStep {
  content: string
  status: PlanStepStatus
}

/** A file a tool call changes (ACP tool call content of type `diff`).
 *  `oldText` is null for a file the call creates. */
export interface FileDiff {
  path: string
  oldText: string | null
  newText: string
}

/** One mode the agent offers (its session/new answer, via acp.create). */
export interface AcpMode {
  id: string
  name: string
}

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
  /** role 'plan': the turn's plan, replaced whole by each plan update. */
  plan?: PlanStep[]
  /** role 'tool': the files the call changes, when the agent sent them. */
  diffs?: FileDiff[]
  /** role 'mode': the mode the agent switched to. */
  modeId?: string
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
  if (kind === 'plan') {
    // Each plan update is the whole plan: one card per turn, updated in place.
    const steps = planSteps(u.entries)
    const card = turnEntries(entries).find((e) => e.role === 'plan')
    if (card) card.plan = steps
    else if (steps.length) entries.push({ role: 'plan', parts: [], plan: steps })
    return 0
  }
  if (kind === 'current_mode_update') {
    const modeId = typeof u.currentModeId === 'string' ? u.currentModeId : ''
    if (modeId) entries.push({ role: 'mode', parts: [], modeId })
    return 0
  }
  if (kind === 'tool_call' || kind === 'tool_call_update') {
    const id = String(u.toolCallId ?? '')
    const title = typeof u.title === 'string' ? u.title : ''
    const status = typeof u.status === 'string' ? u.status : undefined
    // Content, when sent, replaces the call's earlier content.
    const diffs = Array.isArray(u.content) ? fileDiffs(u.content) : undefined
    const existing = id ? entries.find((e) => e.toolCallId === id) : undefined
    if (existing) {
      if (title) existing.parts.splice(0, existing.parts.length, title)
      if (status) existing.status = status
      if (diffs) existing.diffs = diffs.length ? diffs : undefined
      return 0
    }
    entries.push({
      role: 'tool', parts: [title || id], toolCallId: id || undefined, status,
      ...(diffs?.length ? { diffs } : {}),
    })
    return (title || id).length
  }
  return 0
}

/** The entries of the current turn: those after the last prompt. */
function turnEntries(entries: TranscriptEntry[]): TranscriptEntry[] {
  for (let i = entries.length - 1; i >= 0; i--) {
    if (entries[i].role === 'user') return entries.slice(i + 1)
  }
  return entries
}

function planSteps(raw: unknown): PlanStep[] {
  if (!Array.isArray(raw)) return []
  return raw
    .filter((e): e is Record<string, unknown> => !!e && typeof e === 'object' && typeof e.content === 'string' && !!e.content)
    .map((e) => ({
      content: e.content as string,
      status: e.status === 'in_progress' || e.status === 'completed' ? e.status : 'pending',
    }))
}

function fileDiffs(content: unknown[]): FileDiff[] {
  return content
    .filter((c): c is Record<string, unknown> => !!c && typeof c === 'object')
    .filter((c) => c.type === 'diff' && typeof c.path === 'string' && !!c.path && typeof c.newText === 'string')
    .map((c) => ({ path: c.path as string, oldText: typeof c.oldText === 'string' ? c.oldText : null, newText: c.newText as string }))
}

/** How far a plan is: steps done, steps in all, and the step under way
 *  (the first in progress, else the first not done; '' when all are done). */
export function planProgress(steps: PlanStep[]): { done: number; total: number; current: string } {
  const done = steps.filter((s) => s.status === 'completed').length
  const current = steps.find((s) => s.status === 'in_progress') ?? steps.find((s) => s.status !== 'completed')
  return { done, total: steps.length, current: current?.content ?? '' }
}

export interface DiffLine {
  op: ' ' | '+' | '-'
  text: string
}

/** Beyond this many line pairs between the first and last change, the lines
 *  are listed as removed then added instead of matched (a line-matching table
 *  of that size would stall the window). */
export const DIFF_MATCH_MAX_CELLS = 4_000_000

/** The line diff of a change: unchanged lines, removals and additions in order. */
export function lineDiff(oldText: string | null, newText: string): DiffLine[] {
  const a = splitLines(oldText ?? '')
  const b = splitLines(newText)
  let head = 0
  while (head < a.length && head < b.length && a[head] === b[head]) head++
  let tail = 0
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++
  const x = a.slice(head, a.length - tail)
  const y = b.slice(head, b.length - tail)
  const out: DiffLine[] = a.slice(0, head).map((text) => ({ op: ' ', text }))
  if (x.length * y.length > DIFF_MATCH_MAX_CELLS) {
    for (const text of x) out.push({ op: '-', text })
    for (const text of y) out.push({ op: '+', text })
  } else {
    // Longest common subsequence, walked front to back.
    const n = x.length
    const m = y.length
    const lcs = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1))
    for (let i = n - 1; i >= 0; i--) {
      for (let j = m - 1; j >= 0; j--) {
        lcs[i][j] = x[i] === y[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1])
      }
    }
    let i = 0
    let j = 0
    while (i < n && j < m) {
      if (x[i] === y[j]) { out.push({ op: ' ', text: x[i] }); i++; j++ }
      else if (lcs[i + 1][j] >= lcs[i][j + 1]) out.push({ op: '-', text: x[i++] })
      else out.push({ op: '+', text: y[j++] })
    }
    while (i < n) out.push({ op: '-', text: x[i++] })
    while (j < m) out.push({ op: '+', text: y[j++] })
  }
  for (const text of a.slice(a.length - tail)) out.push({ op: ' ', text })
  return out
}

export function diffStat(lines: DiffLine[]): { added: number; removed: number } {
  let added = 0
  let removed = 0
  for (const l of lines) {
    if (l.op === '+') added++
    else if (l.op === '-') removed++
  }
  return { added, removed }
}

function splitLines(text: string): string[] {
  if (!text) return []
  const lines = text.split('\n')
  if (lines[lines.length - 1] === '') lines.pop()
  return lines
}

/** A changed file's path as the pane shows it: relative to the pane's
 *  folder when it lies inside it, else as the agent sent it. */
export function displayPath(path: string, cwd: string): string {
  const norm = (p: string) => p.replace(/\\/g, '/')
  const base = norm(cwd).replace(/\/+$/, '')
  const file = norm(path)
  return base && file.startsWith(`${base}/`) ? file.slice(base.length + 1) : path
}

/** A mode's name as the agent gave it, else its id. */
export function modeName(modes: AcpMode[], modeId: string): string {
  return modes.find((m) => m.id === modeId)?.name || modeId
}

/** The modes of an acp.create answer, as the pane keeps them. */
export function modesFromSession(raw: unknown): { current: string; available: AcpMode[] } {
  const m = raw && typeof raw === 'object' ? raw as Record<string, unknown> : {}
  const available = (Array.isArray(m.availableModes) ? m.availableModes : [])
    .filter((x): x is Record<string, unknown> => !!x && typeof x === 'object' && typeof x.id === 'string' && !!x.id)
    .map((x) => ({ id: x.id as string, name: typeof x.name === 'string' && x.name ? x.name : x.id as string }))
  return { current: typeof m.currentModeId === 'string' ? m.currentModeId : '', available }
}

/** The pane's text in reading order, for everything that reads a pane's
 *  "buffer" (context share, stage summaries, sentinel and question scans). */
export function transcriptText(entries: TranscriptEntry[]): string {
  return entries
    .filter((e) => e.role !== 'thought' && e.role !== 'plan' && e.role !== 'mode' && e.delivery !== 'unsent')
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
