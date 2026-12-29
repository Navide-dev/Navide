// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ArenaPanel from '../ArenaPanel.vue'

const run = {
  id: 'r1', workspace: '/w', task: 'x', base_branch: 'main', base_sha: '1', state: 'running', check_command: '', time_limit_min: 15, budget_usd: 3, created_at: 0,
  candidates: ['A', 'B'].map((id) => ({ id, agent: 'claude', model: id, pane_id: '', worktree: `/w-${id}`, branch: id, rating: 0, adopted: false, stopped: '' })),
}
const stat = { files: 0, added: 0, deleted: 0, protected: [], spend: { usd: 0, tokens: 0, unpriced_calls: 0, available: false }, over_time: false, over_budget: false }
const status = { run, elapsed_s: 0, candidates: [{ id: 'A', ...stat }, { id: 'B', ...stat }] }
const changed = { path: 'b.txt', protected: false, by: { B: { added: 1, deleted: 0, status: 'A', binary: false } } }

describe('ArenaPanel – a candidate whose changes could not be read', () => {
  let wrapper: VueWrapper
  afterEach(() => wrapper?.unmount())

  async function compareTab(answer: Record<string, unknown>): Promise<string> {
    const request = async (type: string): Promise<unknown> =>
      type === 'arena.compare' ? { ok: true, ...answer } : { ok: true, diff: '+b' }
    wrapper = mount(ArenaPanel as never, {
      attachTo: document.body,
      props: { open: true, runs: [run], runId: 'r1', status, paneAlive: () => false, request } as never,
      global: { mocks: { $t: (k: string) => k }, directives: { truncate: {} } },
    })
    document.querySelector<HTMLElement>('[data-testid="arena-tab-compare"]')!.click()
    await flushPromises()
    return document.querySelector('[data-testid="arena-compare"]')!.textContent!
  }
  const said = (): string[] => [...document.querySelectorAll('[data-testid="arena-unread"]')].map((p) => p.textContent!)

  it('says so instead of "no changes"', async () => {
    const text = await compareTab({ files: [], unread: ['A'] })
    expect(said()).toEqual(['A · error.load-failed'])
    expect(text).not.toContain('arena.compare.no-changes')
    // Nor "0 files" in its row; the other one's stays.
    expect(text.match(/arena\.col\.files/g)).toHaveLength(1)
  })

  it('still shows what the others changed, and does not call it unchanged', async () => {
    const text = await compareTab({ files: [changed], unread: ['A'] })
    expect(said()).toEqual(['A · error.load-failed'])
    expect(text).toContain('b.txt')
    expect(text).not.toContain('arena.compare.unchanged')
  })

  it('stays as it was when all of them were read', async () => {
    expect(await compareTab({ files: [] })).toContain('arena.compare.no-changes')
    expect(said()).toEqual([])
  })
})
