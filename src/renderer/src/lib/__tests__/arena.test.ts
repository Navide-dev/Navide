import { describe, expect, it } from 'vitest'
import { accountName, carryOnTask, releasablePanes, answerDiff, answerVotes, reviewPromptText, createAnswerQueue, sharedAccountRows, stopAnswerer, answerPaneName, answerPreview, answerProgress, answersOverTime, arenaDiffLines, arenaPaneName, defaultMixPicks, candidatesToStop, defaultArenaLineup, formatElapsed, splitArenaRuns, type ArenaAnswerCandidate, type ArenaAnswerRun, type ArenaRun, type ArenaStatus } from '../arena'

function status(overrides: Partial<ArenaStatus['candidates'][number]>[], stopped: string[] = []): ArenaStatus {
  const ids = ['A', 'B', 'C'].slice(0, overrides.length)
  return {
    elapsed_s: 0,
    run: {
      id: 'r1', workspace: '/w', task: 't', base_sha: 'abc', base_branch: 'main', check_command: '',
      time_limit_min: 30, budget_usd: 3, created_at: 0, state: 'running',
      candidates: ids.map((id, i) => ({
        id, agent: 'claude', model: '', slug: id, branch: `arena/r1/${id}`, worktree: `/w/${id}`,
        pane_id: `p${id}`, stopped: stopped[i] ?? '', rating: 0, adopted: false,
      })),
    },
    candidates: ids.map((id, i) => ({
      id, files: 0, added: 0, deleted: 0, protected: [],
      spend: { usd: 0, tokens: 0, unpriced_calls: 0, available: true },
      over_time: false, over_budget: false, ...overrides[i],
    })),
  }
}

describe('model arena rules', () => {
  it('stops a live candidate over budget first, then over time, and never twice', () => {
    const s = status([{ over_budget: true, over_time: true }, { over_time: true }, {}])
    expect(candidatesToStop(s, () => true)).toEqual([
      { id: 'A', paneId: 'pA', reason: 'budget' },
      { id: 'B', paneId: 'pB', reason: 'time' },
    ])
    const again = status([{ over_budget: true }, { over_time: true }], ['budget', ''])
    expect(candidatesToStop(again, (id) => id !== 'pB')).toEqual([])
    // A record pointing at a pane in some other folder is not acted on.
    expect(candidatesToStop(s, (_id, worktree) => worktree === '/w/B')).toEqual([{ id: 'B', paneId: 'pB', reason: 'time' }])
  })

  it('lines up claude models by default and fills to the minimum otherwise', () => {
    expect(defaultArenaLineup(['codex', 'claude'])).toEqual([
      { agent: 'claude', model: 'claude-opus-5-5' },
      { agent: 'claude', model: 'claude-sonnet-5-5' },
      { agent: 'claude', model: 'claude-fable-5-2' },
    ])
    expect(defaultArenaLineup(['codex'])).toEqual([{ agent: 'codex', model: '' }, { agent: 'codex', model: '' }])
  })

  it('formats names and durations', () => {
    expect(arenaPaneName('ab12', { id: 'B', slug: 'claude-opus-5-5' })).toBe('arena-ab12-B-claude-opus-5-5')
    expect(formatElapsed(65)).toBe('1:05')
    expect(formatElapsed(3725)).toBe('1:02:05')
  })

  it('colours a unified diff, keeping file headers out of add/del', () => {
    const lines = arenaDiffLines('diff --git a/x b/x\nindex 1..2\n--- a/x\n+++ b/x\n@@ -1 +1,2 @@\n keep\n-old\n+new\n')
    expect(lines.map((l) => l.kind)).toEqual(['meta', 'meta', 'meta', 'meta', 'hunk', 'ctx', 'del', 'add'])
  })

  it('starts a mix from the adopted candidate and leaves sensitive files out', () => {
    const by = (ids: string[]) => Object.fromEntries(ids.map((id) => [id, { added: 1, deleted: 0, status: 'M', binary: false }]))
    const files = [
      { path: 'a.ts', protected: false, by: by(['A', 'B']) },
      { path: 'b.ts', protected: false, by: by(['A']) },
      { path: 'package.json', protected: true, by: by(['B']) },
    ]
    expect(defaultMixPicks(files, ['A', 'B'], 'B')).toEqual({ 'a.ts': 'B', 'b.ts': 'A', 'package.json': '' })
  })
})

describe('arena answer mode (Ask several)', () => {
  const cand = (id: string, status: ArenaAnswerCandidate['status'], owned = true): ArenaAnswerCandidate => ({
    id, agent: 'claude', model: '', pane_id: `p-${id}`, owned, status, answer: '', error: '', tokens: 0,
    started_at: 0, finished_at: 0, stopped: '', rating: 0, adopted: false,
  })
  const run = (cands: ArenaAnswerCandidate[]): ArenaAnswerRun => ({
    id: 'r9', mode: 'answer', workspace: '/w', task: 'q', source_pane_id: '', time_limit_min: 15, budget_usd: 3,
    created_at: 0, state: 'running', candidates: cands,
  })

  it('keeps code and answer runs apart', () => {
    const code = { id: 'c1', state: 'running' } as unknown as ArenaRun
    const ans = run([cand('A', 'queued'), cand('B', 'queued')])
    expect(splitArenaRuns([code, ans])).toEqual({ code: [code], answer: [ans] })
  })

  it('counts finished answers, failed ones included', () => {
    expect(answerProgress(run([cand('A', 'done'), cand('B', 'failed'), cand('C', 'answering')]))).toEqual({ finished: 2, done: 1, total: 3 })
  })

  it('names new answerer panes after the run and the model', () => {
    expect(answerPaneName('ab12', { id: 'A', agent: 'claude', model: 'claude-opus-5-5' })).toBe('ask-ab12-A-claude-opus-5-5')
    expect(answerPaneName('ab12', { id: 'B', agent: 'Codex', model: '' })).toBe('ask-ab12-B-codex')
  })

  it('previews the first lines of a long answer', () => {
    const text = Array.from({ length: 20 }, (_, i) => `line ${i}`).join('\n')
    expect(answerPreview(text, 3)).toEqual({ text: 'line 0\nline 1\nline 2', more: true })
    expect(answerPreview('short\n\n', 3)).toEqual({ text: 'short', more: false })
  })

  it('stops only candidates still out past the time limit', () => {
    const r = run([cand('A', 'answering'), cand('B', 'done'), cand('C', 'queued', false)])
    const rows = r.candidates.map((c) => ({ id: c.id, status: c.status, tokens: 0, elapsed_s: 0, over_time: true }))
    expect(answersOverTime({ run: r, elapsed_s: 999, candidates: rows })).toEqual([
      { id: 'A', paneId: 'p-A', owned: true },
      { id: 'C', paneId: 'p-C', owned: false },
    ])
  })
})

describe('arena answer estimate helpers', () => {
  it('flags rows that draw on the same account of the same CLI', () => {
    expect(sharedAccountRows([
      { agent: 'claude', account: '__default__' },
      { agent: 'codex', account: '__default__' },
      { agent: 'claude', account: '__default__' },
      { agent: 'claude', account: 'spare' },
    ])).toEqual([0, 2])
  })

  it('names an account slot, falling back for an unnamed one', () => {
    const row = { accounts: [{ slot_id: '__default__', name: '' }, { slot_id: 'spare', name: 'Spare' }] }
    expect(accountName(row, 'spare', 'Default')).toBe('Spare')
    expect(accountName(row, '__default__', 'Default')).toBe('Default')
  })
})

describe('stopping an answerer (batch 1 review)', () => {
  it('takes back a question still queued for a borrowed pane, once', () => {
    const cancelled: number[] = []
    const q = createAnswerQueue((id) => { cancelled.push(id); return true })
    q.track('r1', 'A', 7)
    q.track('r1', 'B', 8)
    q.settle('r1', 'B') // B's question went in: nothing to take back
    expect(q.withdraw('r1', 'A')).toBe(true)
    expect(q.withdraw('r1', 'A')).toBe(false)
    expect(q.withdraw('r1', 'B')).toBe(false)
    expect(cancelled).toEqual([7])
  })

  it('records the stop before it takes the question back, after interrupting a pane the run opened', async () => {
    const order: string[] = []
    const queue = { withdraw: () => { order.push('withdraw'); return true } }
    await stopAnswerer({
      runId: 'r1', cid: 'A', queue,
      fail: async () => { order.push('fail') },
      interrupt: async () => { order.push('interrupt') },
    })
    expect(order).toEqual(['interrupt', 'fail', 'withdraw'])
    order.length = 0
    await stopAnswerer({ runId: 'r1', cid: 'B', queue, fail: async () => { order.push('fail') } })
    expect(order).toEqual(['fail', 'withdraw'])
  })
})

describe('compare, vote, merge helpers (P3)', () => {
  it('diffs two answers line by line, keeping common lines', () => {
    expect(answerDiff('a\nb\nc\n', 'a\nB\nc\nd')).toEqual([
      { kind: 'same', text: 'a' },
      { kind: 'del', text: 'b' },
      { kind: 'add', text: 'B' },
      { kind: 'same', text: 'c' },
      { kind: 'add', text: 'd' },
    ])
    expect(answerDiff('x', 'x')).toEqual([{ kind: 'same', text: 'x' }])
  })

  it('counts the user vote and finished judges only', () => {
    const run = {
      id: 'r', mode: 'answer', workspace: '/w', task: 'q', source_pane_id: '', time_limit_min: 15, budget_usd: 3,
      created_at: 0, state: 'answered',
      candidates: [
        { id: 'A', vote: true, status: 'done', answer: 'one', model: '', agent: 'claude' },
        { id: 'B', vote: false, status: 'done', answer: 'two', model: '', agent: 'codex' },
        { id: 'C', status: 'failed', answer: '', model: '', agent: 'codex' },
      ],
      judges: [
        { id: 'J1', status: 'done', vote: 'B' },
        { id: 'J2', status: 'done', vote: 'B' },
        { id: 'J3', status: 'answering', vote: '' },
      ],
    } as unknown as ArenaAnswerRun
    expect(answerVotes(run)).toEqual({ A: { user: true, judges: 0 }, B: { user: false, judges: 2 }, C: { user: false, judges: 0 } })
    expect(reviewPromptText(run, 'keep A')).toBe('q\n\none\n\ntwo\n\nkeep A')
  })
})

describe('adopt and clean up (P4)', () => {
  const slot = (id: string, owned: boolean, pane: string) => ({ id, owned, pane_id: pane })
  const run = {
    id: 'ab12', candidates: [slot('A', true, 'p1'), slot('B', false, 'p2'), slot('C', true, 'p3')],
    judges: [slot('J1', true, 'p4')], merges: [slot('M1', true, '')],
  } as unknown as ArenaAnswerRun

  it('releases only panes the run opened that still carry the name it gave them', () => {
    const names: Record<string, string> = {
      p1: 'ask-ab12-A-claude-opus-5-5', // opened by the run
      p2: 'ask-ab12-B-codex', // lent by the user: never released, whatever its name
      p3: 'my-own-pane', // renamed, or a pane id the record was pointed at
      p4: 'ask-ab12-J1-claude',
    }
    expect(releasablePanes(run, (id) => names[id]).map((r) => r.id)).toEqual(['A', 'J1'])
    expect(releasablePanes(run, () => null)).toEqual([])
  })

  it('opens a carried-on pane with the question and the answer', () => {
    expect(carryOnTask(' Which DB? ', 'Postgres\n', 'Carry on:')).toBe('Carry on:\n\nWhich DB?\n\nPostgres')
  })
})
