// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ArenaPanel from '../ArenaPanel.vue'

const run = {
  id: 'r1', workspace: '/w', task: 'x', base_branch: 'main', base_sha: '1', state: 'running', check_command: '', time_limit_min: 15, budget_usd: 3, created_at: 0,
  candidates: ['A', 'B'].map((id) => ({ id, agent: 'claude', model: id, pane_id: '', worktree: `/w-${id}`, branch: id, rating: 0, adopted: false, stopped: '' })),
}

describe('ArenaPanel – inner repositories that were not checked', () => {
  let wrapper: VueWrapper
  afterEach(() => wrapper?.unmount())

  async function mergeTab(extra: Record<string, unknown>): Promise<Element | null> {
    const request = async (type: string): Promise<unknown> =>
      type === 'arena.merge_preview'
        ? { ok: true, branch: 'main', expected_branch: 'main', dirty: false, new_commits: [], ...extra }
        : { ok: true, files: [] }
    wrapper = mount(ArenaPanel as never, {
      attachTo: document.body,
      props: { open: true, runs: [run], runId: 'r1', status: null, paneAlive: () => false, request } as never,
      global: { mocks: { $t: (k: string, a?: Record<string, unknown>) => (a?.names ? `${k}|${a.names}` : k) }, directives: { truncate: {} } },
    })
    document.querySelector<HTMLElement>('[data-testid="arena-tab-merge"]')!.click()
    await flushPromises()
    expect(document.querySelector('[data-testid="arena-merge-preview"]')).not.toBeNull()
    return document.querySelector('[data-testid="arena-merge-not-looked"]')
  }

  it('says nothing when all of them were', async () => {
    expect(await mergeTab({})).toBeNull()
  })

  it('names them', async () => {
    expect((await mergeTab({ not_looked: ['libs/one', 'two'] }))?.textContent).toBe('arena.merge.not-looked|libs/one, two')
  })

  it('names five and counts the rest', async () => {
    expect((await mergeTab({ not_looked: ['a', 'b', 'c', 'd', 'e', 'f', 'g'] }))?.textContent).toBe('arena.merge.not-looked|a, b, c, d, e (+2)')
  })
})
