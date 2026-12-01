/**
 * Model arena (experimental): one task sent to 2-4 models, each in its own git
 * worktree and CLI pane. The backend (arena.py) owns worktrees, records, diff
 * stats and merges; these are the shapes it answers with and the pure rules
 * the window applies on top.
 */

export const ARENA_MIN_CANDIDATES = 2
export const ARENA_MAX_CANDIDATES = 4
export const ARENA_DEFAULT_CANDIDATES = 3
export const ARENA_DEFAULT_TIME_LIMIT_MIN = 30
export const ARENA_DEFAULT_BUDGET_USD = 3

/** Model ids offered as suggestions per CLI. Free text stays allowed: ids
 *  change with every vendor release, the same reason the spawn dialog's Model
 *  field is a text box. */
export const ARENA_MODEL_SUGGESTIONS: Readonly<Record<string, readonly string[]>> = {
  claude: ['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-fable-5-2', 'claude-haiku-5-5'],
}

export interface ArenaCandidateInput {
  agent: string
  model: string
}

export interface ArenaCandidate extends ArenaCandidateInput {
  id: string
  effort?: string
  slug: string
  branch: string
  worktree: string
  pane_id: string
  /** '' while running; 'time' / 'budget' once the window stopped it at a limit, 'user' by hand. */
  stopped: string
  rating: number
  adopted: boolean
}

export interface ArenaRun {
  id: string
  /** Absent on code runs recorded before answer mode existed. */
  mode?: 'code'
  workspace: string
  task: string
  base_sha: string
  base_branch: string
  check_command: string
  time_limit_min: number
  budget_usd: number
  created_at: number
  state: 'running' | 'merged' | 'kept' | 'closed'
  candidates: ArenaCandidate[]
  dirty_base?: boolean
  merge?: { mode: string; branch: string; commit?: string; ok: boolean; candidate: string; at: number } | null
}

export interface ArenaSpend {
  usd: number
  tokens: number
  unpriced_calls: number
  available: boolean
}

export interface ArenaCandidateStatus {
  id: string
  files: number
  added: number
  deleted: number
  protected: string[]
  spend: ArenaSpend
  over_time: boolean
  over_budget: boolean
}

export interface ArenaStatus {
  run: ArenaRun
  elapsed_s: number
  candidates: ArenaCandidateStatus[]
}

/** The default lineup: up to ARENA_DEFAULT_CANDIDATES rows, claude's
 *  suggested models first when claude is enabled, else one row per enabled
 *  CLI that takes a model. */
export function defaultArenaLineup(agentKeys: readonly string[]): ArenaCandidateInput[] {
  if (agentKeys.includes('claude')) {
    return ARENA_MODEL_SUGGESTIONS.claude.slice(0, ARENA_DEFAULT_CANDIDATES).map((model) => ({ agent: 'claude', model }))
  }
  const rows = agentKeys.slice(0, ARENA_DEFAULT_CANDIDATES).map((agent) => ({ agent, model: '' }))
  while (rows.length && rows.length < ARENA_MIN_CANDIDATES) rows.push({ ...rows[0] })
  return rows
}

/** Is `paneId` a live pane of this candidate? The pane id comes from the run
 *  record, which sits inside the repository; the caller checks it against a
 *  live pane whose folder IS the candidate's worktree before acting on it. */
export type ArenaPaneCheck = (paneId: string, worktree: string) => boolean

/** Which candidates the window should stop now: over a limit, still running,
 *  and with a live pane of their own to interrupt. */
export function candidatesToStop(
  status: ArenaStatus,
  paneLive: ArenaPaneCheck,
): { id: string; paneId: string; reason: 'time' | 'budget' }[] {
  const out: { id: string; paneId: string; reason: 'time' | 'budget' }[] = []
  for (const row of status.candidates) {
    const cand = status.run.candidates.find((c) => c.id === row.id)
    if (!cand || cand.stopped || !cand.pane_id || !paneLive(cand.pane_id, cand.worktree)) continue
    if (row.over_budget) out.push({ id: row.id, paneId: cand.pane_id, reason: 'budget' })
    else if (row.over_time) out.push({ id: row.id, paneId: cand.pane_id, reason: 'time' })
  }
  return out
}

/** The pane title for a candidate: short enough for a narrow pane header. */
export function arenaPaneName(runId: string, cand: Pick<ArenaCandidate, 'id' | 'slug'>): string {
  return `arena-${runId}-${cand.id}-${cand.slug}`
}

/** "m:ss" under an hour, "h:mm:ss" above. */
export function formatElapsed(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}

/** One row of the compare view's file table (arena.compare). */
export interface ArenaCompareFile {
  path: string
  protected: boolean
  by: Record<string, { added: number; deleted: number; status: string; binary: boolean }>
}

export type ArenaDiffLineKind = 'add' | 'del' | 'hunk' | 'meta' | 'ctx'

/** A unified diff split into lines the diff columns can colour. The file
 *  header lines (diff --git, index, ---/+++) are 'meta', not add/del. */
export function arenaDiffLines(text: string): { kind: ArenaDiffLineKind; text: string }[] {
  const out: { kind: ArenaDiffLineKind; text: string }[] = []
  let inHeader = true
  for (const line of text.replace(/\n$/, '').split('\n')) {
    if (line.startsWith('diff --git ')) inHeader = true
    if (line.startsWith('@@')) {
      inHeader = false
      out.push({ kind: 'hunk', text: line })
    } else if (inHeader) {
      out.push({ kind: 'meta', text: line })
    } else if (line.startsWith('+')) {
      out.push({ kind: 'add', text: line })
    } else if (line.startsWith('-')) {
      out.push({ kind: 'del', text: line })
    } else {
      out.push({ kind: 'ctx', text: line })
    }
  }
  return out
}

/** The merge tab's starting mix: every changed file from the adopted
 *  candidate when it touched the file, else from the first one that did;
 *  sensitive files start unpicked (''), so taking one is a deliberate act. */
export function defaultMixPicks(
  files: readonly ArenaCompareFile[],
  candidateIds: readonly string[],
  adopted: string,
): Record<string, string> {
  const picks: Record<string, string> = {}
  for (const f of files) {
    if (f.protected) {
      picks[f.path] = ''
      continue
    }
    picks[f.path] = adopted && f.by[adopted] ? adopted : (candidateIds.find((id) => f.by[id]) ?? '')
  }
  return picks
}

// ── Answer mode (plan c2c210) ──────────────────────────────────────────────
// One question to 2-4 panes, no git: arena.py records the run, arena_answers.py
// files each pane's reply off its turn end, and the window types the question
// in and shows the answers side by side.

export type ArenaMode = 'code' | 'answer'
export type ArenaAnswerStatus = 'queued' | 'answering' | 'done' | 'failed'
export const ARENA_ANSWER_DEFAULT_TIME_LIMIT_MIN = 15

/** A lineup row in the start dialog's answer mode: a new pane for `agent`
 *  (and `model`), or `paneId`, a pane already open that the run borrows. */
export interface ArenaAnswerInput {
  agent: string
  model: string
  paneId?: string
  /** Account slot a new pane opens under ('' = the CLI's current one). */
  account?: string
  /** The estimate's tokens for this row when the question went out. */
  estTokens?: number
}

/** arena.estimate (arena_estimate.py): per answerer and in total. Advice only. */
export type ArenaQuotaLevel = 'ok' | 'warn' | 'danger' | 'unknown'
export interface ArenaEstimateRow {
  index: number
  agent: string
  model: string
  account: string
  input_tokens: number
  output_tokens: number
  from_history: boolean
  usd: number | null
  quota: { used_pct: number | null; level: ArenaQuotaLevel; exhausted: boolean }
  suggest_account: string | null
  accounts: { slot_id: string; name: string }[]
}
export interface ArenaEstimate {
  candidates: ArenaEstimateRow[]
  total_tokens: number
  total_usd: number | null
  unpriced: number
  budget_usd: number
  over_budget: boolean
}

/** Rows that share one account of one CLI with another row: they draw on the
 *  same quota at the same moment. Indexes into `rows`. */
export function sharedAccountRows(rows: readonly { agent: string; account: string }[]): number[] {
  const seen = new Map<string, number[]>()
  rows.forEach((r, i) => {
    const key = `${r.agent}\u0000${r.account}`
    seen.set(key, [...(seen.get(key) ?? []), i])
  })
  return [...seen.values()].filter((ids) => ids.length > 1).flat().sort((a, b) => a - b)
}

/** An account's display name in the estimate's list ('' slot names fall back). */
export function accountName(row: Pick<ArenaEstimateRow, 'accounts'>, slotId: string, fallback: string): string {
  return row.accounts.find((a) => a.slot_id === slotId)?.name || fallback
}

export interface ArenaAnswerCandidate {
  id: string
  agent: string
  model: string
  effort?: string
  account?: string
  est_tokens?: number
  pane_id: string
  /** Opened for this run (true) or borrowed from the user (false). */
  owned: boolean
  status: ArenaAnswerStatus
  answer: string
  error: string
  tokens: number
  started_at: number
  finished_at: number
  stopped: string
  rating: number
  adopted: boolean
}

export interface ArenaAnswerRun {
  id: string
  mode: 'answer'
  workspace: string
  task: string
  source_pane_id: string
  time_limit_min: number
  budget_usd: number
  created_at: number
  state: 'running' | 'answered' | 'closed'
  candidates: ArenaAnswerCandidate[]
}

export interface ArenaAnswerRowStatus {
  id: string
  status: ArenaAnswerStatus
  tokens: number
  elapsed_s: number
  over_time: boolean
}

export interface ArenaAnswerStatusReply {
  run: ArenaAnswerRun
  elapsed_s: number
  candidates: ArenaAnswerRowStatus[]
}

export function isAnswerRun(run: { mode?: string } | null | undefined): run is ArenaAnswerRun {
  return run?.mode === 'answer'
}

/** arena.list mixes both modes; the window keeps them apart. */
export function splitArenaRuns(runs: readonly (ArenaRun | ArenaAnswerRun)[]): { code: ArenaRun[]; answer: ArenaAnswerRun[] } {
  const code: ArenaRun[] = []
  const answer: ArenaAnswerRun[] = []
  for (const run of runs) {
    if (isAnswerRun(run)) answer.push(run)
    else code.push(run as ArenaRun)
  }
  return { code, answer }
}

/** The pane title for an answerer the run opened. */
export function answerPaneName(runId: string, cand: Pick<ArenaAnswerCandidate, 'id' | 'agent' | 'model'>): string {
  const label = (cand.model || cand.agent).toLowerCase().replace(/[^a-z0-9.-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 32) || 'cli'
  return `ask-${runId}-${cand.id}-${label}`
}

/** How far the run is: finished candidates (done or failed) of all. */
export function answerProgress(run: ArenaAnswerRun): { finished: number; done: number; total: number } {
  const done = run.candidates.filter((c) => c.status === 'done').length
  const failed = run.candidates.filter((c) => c.status === 'failed').length
  return { finished: done + failed, done, total: run.candidates.length }
}

/** The first `lines` lines of an answer for its card, and whether more follow. */
export function answerPreview(text: string, lines = 12): { text: string; more: boolean } {
  const all = text.replace(/\s+$/, '').split('\n')
  return { text: all.slice(0, lines).join('\n'), more: all.length > lines }
}

/** Candidates still out past the run's time limit, with their pane. */
export function answersOverTime(status: ArenaAnswerStatusReply): { id: string; paneId: string; owned: boolean }[] {
  const out: { id: string; paneId: string; owned: boolean }[] = []
  for (const row of status.candidates) {
    if (!row.over_time) continue
    const cand = status.run.candidates.find((c) => c.id === row.id)
    if (cand && (cand.status === 'queued' || cand.status === 'answering')) out.push({ id: cand.id, paneId: cand.pane_id, owned: cand.owned })
  }
  return out
}

/** Questions queued for borrowed answerer panes that have not gone in yet,
 *  by run and candidate, so a stop can take them back before the pane frees
 *  up and starts on a question nobody is waiting for. */
export function createAnswerQueue(cancel: (msgId: number) => boolean) {
  const pending = new Map<string, number>()
  const key = (runId: string, cid: string) => `${runId}:${cid}`
  return {
    track(runId: string, cid: string, msgId: number): void {
      pending.set(key(runId, cid), msgId)
    },
    /** The message went in, failed or was cancelled: nothing to take back. */
    settle(runId: string, cid: string): void {
      pending.delete(key(runId, cid))
    },
    /** Cancel the question if it is still queued; whether one was. */
    withdraw(runId: string, cid: string): boolean {
      const id = pending.get(key(runId, cid))
      if (id === undefined) return false
      pending.delete(key(runId, cid))
      return cancel(id)
    },
  }
}

/** Stop one answerer: interrupt its pane when the run opened it, record the
 *  stop — before anything else, so the stop's reason is the one kept — and
 *  then take back a question still queued for it. */
export async function stopAnswerer(opts: {
  runId: string
  cid: string
  queue: Pick<ReturnType<typeof createAnswerQueue>, 'withdraw'>
  fail: () => Promise<unknown>
  interrupt?: () => Promise<unknown>
}): Promise<void> {
  if (opts.interrupt) await opts.interrupt()
  await opts.fail()
  opts.queue.withdraw(opts.runId, opts.cid)
}
