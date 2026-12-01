// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ArenaAnswerBoard from '../ArenaAnswerBoard.vue'
import type { ArenaAnswerRun } from '../../lib/arena'

// Ask several, P3: the board's Compare and Merge tabs ask App.vue for a vote,
// a saved compare table, a judge and a merger; they draw what the run holds.

const modelArgs = (m: string) => `--model ${m}`
const specs = [{ agentKey: 'claude', label: 'Claude Code', modelArgs }, { agentKey: 'codex', label: 'Codex', modelArgs }]

function run(): ArenaAnswerRun {
  const cand = (id: string, answer: string, vote = false) => ({
    id, agent: 'claude', model: `m-${id}`, pane_id: `p-${id}`, owned: true, status: 'done' as const, answer, error: '',
    tokens: 10, started_at: 1, finished_at: 2, stopped: '', rating: 0, adopted: false, vote,
  })
  return {
    id: 'r1', mode: 'answer', workspace: '/w', task: 'Which DB?', source_pane_id: '', time_limit_min: 15, budget_usd: 3,
    created_at: 0, state: 'answered',
    candidates: [cand('A', 'Postgres\nwith pgvector'), cand('B', 'Postgres\nwith SQLite cache', true)],
    judges: [
      { id: 'J1', kind: 'judge', agent: 'codex', model: '', pane_id: 'p-j', owned: true, status: 'done', answer: 'VOTE: 1', error: '', tokens: 0, started_at: 0, finished_at: 0, stopped: '', vote: 'A', reason: 'Simpler.' },
      { id: 'J2', kind: 'judge', agent: 'codex', model: '', pane_id: 'p-k', owned: true, status: 'done', answer: '', error: '', tokens: 0, started_at: 0, finished_at: 0, stopped: '', vote: '', reason: '', vote_invalid: 'void' },
    ],
    merges: [{ id: 'M1', kind: 'merge', agent: 'claude', model: '', pane_id: 'p-m', owned: true, status: 'done', answer: '[A] Postgres [B] cache', error: '', tokens: 0, started_at: 0, finished_at: 0, stopped: '', instruction: 'Take A' }],
    compare_rows: [{ label: 'Cost', cells: { A: 'low', B: 'lower' } }],
  }
}

describe('ArenaAnswerBoard – compare, judge, merge', () => {
  let wrapper: VueWrapper
  afterEach(() => wrapper?.unmount())

  function mountBoard(extra: Record<string, unknown> = {}): VueWrapper {
    wrapper = mount(ArenaAnswerBoard as never, {
      attachTo: document.body,
      props: { open: true, runs: [run()], runId: 'r1', status: null, paneAlive: () => true, agentSpecs: specs, openPanes: [], ...extra } as never,
      global: { mocks: { $t: (k: string, a?: Record<string, unknown>) => (a?.who ? `${k}:${a.who}` : k) }, directives: { truncate: {} } },
    })
    return wrapper
  }
  const q = <T extends Element = HTMLElement>(sel: string) => document.querySelector<T>(sel)

  it('toggles the user vote and shows the judge votes on the card', async () => {
    mountBoard()
    const votes = document.querySelectorAll<HTMLButtonElement>('[data-testid="arena-answer-vote"]')
    votes[1].click()
    expect(wrapper.emitted('vote')?.[0]).toEqual(['r1', 'B', false])
    votes[0].click()
    expect(wrapper.emitted('vote')?.[1]).toEqual(['r1', 'A', true])
    expect(document.querySelectorAll('[data-testid="arena-answer-judge-votes"]')).toHaveLength(1)
  })

  it('diffs two answers, edits and saves the compare table, and asks a judge', async () => {
    mountBoard()
    q<HTMLButtonElement>('[data-testid="arena-answer-tab-compare"]')!.click()
    await flushPromises()
    const diff = q('[data-testid="arena-answer-diff"]')!
    expect(diff.querySelectorAll('.d-del')).toHaveLength(1)
    expect(diff.querySelectorAll('.d-add')).toHaveLength(1)
    expect(document.querySelectorAll('[data-testid="arena-answer-table-row"]')).toHaveLength(1)
    q<HTMLButtonElement>('[data-testid="arena-answer-table-add"]')!.click()
    await flushPromises()
    q<HTMLButtonElement>('[data-testid="arena-answer-table-save"]')!.click()
    const saved = wrapper.emitted('save-compare')?.[0] as [string, { label: string }[]]
    expect(saved[0]).toBe('r1')
    expect(saved[1].map((r) => r.label)).toEqual(['Cost', ''])
    expect(q('[data-testid="arena-answer-judge-row"]')!.textContent).toContain('arena.answer.judge-picked:A · m-A')
    q<HTMLButtonElement>('[data-testid="arena-answer-judge"]')!.click()
    expect(wrapper.emitted('judge')?.[0]).toEqual(['r1', { agent: 'claude', model: '', paneId: '' }])
  })

  it('asks for a merge with the instruction and keeps earlier merges', async () => {
    mountBoard()
    q<HTMLButtonElement>('[data-testid="arena-answer-tab-merge"]')!.click()
    await flushPromises()
    expect(document.querySelectorAll('[data-testid="arena-answer-merge-card"]')).toHaveLength(1)
    const box = q<HTMLTextAreaElement>('[data-testid="arena-merge-instruction"]')!
    box.value = '  Keep A, add the cache  '
    box.dispatchEvent(new Event('input'))
    await flushPromises()
    q<HTMLButtonElement>('[data-testid="arena-answer-merge-go"]')!.click()
    expect(wrapper.emitted('merge')?.[0]).toEqual(['r1', { agent: 'claude', model: '', paneId: '' }, 'Keep A, add the cache'])
  })

  it('marks a void judge vote and keeps the rest of the run on screen', async () => {
    mountBoard()
    q<HTMLButtonElement>('[data-testid="arena-answer-tab-compare"]')!.click()
    await flushPromises()
    expect(document.querySelectorAll('[data-testid="arena-judge-vote-invalid"]')).toHaveLength(1)
    expect(document.querySelectorAll('[data-testid="arena-answer-judge-row"]')).toHaveLength(2)
  })

  it('shows what will be sent, offers "send back" only with a live source pane, then emits the destination', async () => {
    const r = { ...run(), source_pane_id: 'p-src' }
    // No source pane resolved by the window (closed, or not of this workspace).
    mountBoard({ runs: [r], sourcePane: null })
    document.querySelectorAll<HTMLButtonElement>('[data-testid="arena-answer-adopt"]')[0].click()
    await flushPromises()
    expect(q('[data-testid="arena-answer-adopt-panel"] .preview')!.textContent).toBe('Postgres\nwith pgvector')
    expect(q('[data-testid="arena-adopt-source"]')).toBeNull()
    q<HTMLInputElement>('[data-testid="arena-adopt-plan"] input')!.click()
    await flushPromises()
    q<HTMLButtonElement>('[data-testid="arena-adopt-confirm"]')!.click()
    expect(wrapper.emitted('adopt')?.[0]).toEqual(['r1', 'A', 'Postgres\nwith pgvector', 'plan', null])
    wrapper.unmount()
    mountBoard({ runs: [r], sourcePane: { id: 'p-src', name: 'asker' } })
    document.querySelectorAll<HTMLButtonElement>('[data-testid="arena-answer-adopt"]')[0].click()
    await flushPromises()
    // Offered with the pane's name, never pre-selected: copying is the default.
    const source = q('[data-testid="arena-adopt-source"]')!
    expect(source.textContent).toContain('asker')
    expect(source.querySelector<HTMLInputElement>('input')!.checked).toBe(false)
    expect(q<HTMLInputElement>('[data-testid="arena-adopt-copy"] input')!.checked).toBe(true)
  })

  it('after adopting, offers to release the panes the run opened, and emits the ones kept ticked', async () => {
    const releasable = [{ id: 'A', paneId: 'p-A', name: 'ask-r1-A-m' }, { id: 'J1', paneId: 'p-j', name: 'ask-r1-J1-c' }]
    mountBoard({ releasable })
    document.querySelectorAll<HTMLButtonElement>('[data-testid="arena-answer-adopt"]')[1].click()
    await flushPromises()
    q<HTMLButtonElement>('[data-testid="arena-adopt-confirm"]')!.click()
    await flushPromises()
    const boxes = document.querySelectorAll<HTMLInputElement>('[data-testid="arena-answer-cleanup-panel"] input[type="checkbox"]')
    expect(boxes).toHaveLength(2)
    boxes[1].click()
    await flushPromises()
    q<HTMLButtonElement>('[data-testid="arena-cleanup-confirm"]')!.click()
    expect(wrapper.emitted('cleanup')?.[0]).toEqual(['r1', ['p-A']])
  })

  it('shows a refused "save into a plan" on the answers tab, on the card it came from', async () => {
    mountBoard()
    document.querySelectorAll<HTMLButtonElement>('[data-testid="arena-answer-adopt"]')[1].click()
    await flushPromises()
    q<HTMLInputElement>('[data-testid="arena-adopt-plan"] input')!.click()
    await flushPromises()
    q<HTMLButtonElement>('[data-testid="arena-adopt-confirm"]')!.click()
    await wrapper.setProps({ error: 'plan folder is read-only' })
    const cards = document.querySelectorAll('[data-testid="arena-answer-card"]')
    expect(cards[0].querySelector('[data-testid="arena-answer-adopt-error"]')).toBeNull()
    expect(cards[1].querySelector('[data-testid="arena-answer-adopt-error"]')!.textContent).toBe('plan folder is read-only')
    // A judge or merge refusal stays on its own tab, as before.
    q<HTMLButtonElement>('[data-testid="arena-answer-tab-compare"]')!.click()
    await flushPromises()
    q<HTMLButtonElement>('[data-testid="arena-answer-judge"]')!.click()
    await wrapper.setProps({ error: 'no judge pane' })
    expect(q('.err[role="alert"]')!.textContent).toBe('no judge pane')
    q<HTMLButtonElement>('button[role="tab"]')!.click()
    await flushPromises()
    expect(q('[data-testid="arena-answer-adopt-error"]')).toBeNull()
  })
})
