// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ArenaStartDialog from '../ArenaStartDialog.vue'
import { ARENA_MAX_CANDIDATES_DEFAULT, setArenaMaxCandidates } from '../../composables/useArenaPrefs'
import { arenaCandidateId } from '../../lib/arena'

// How many models a lineup may have is a setting (plan_054cc6 B8): 8 by
// default, or no limit.

const modelArgs = (m: string) => `--model ${m}`
const specs = [{ agentKey: 'claude', label: 'Claude Code', modelArgs }]

describe('ArenaStartDialog – lineup size', () => {
  let wrapper: VueWrapper
  afterEach(() => {
    wrapper?.unmount()
    setArenaMaxCandidates(ARENA_MAX_CANDIDATES_DEFAULT)
  })

  async function open(): Promise<void> {
    wrapper = mount(ArenaStartDialog as never, {
      attachTo: document.body,
      props: { open: true, workspace: '/w', agentSpecs: specs, answerEnabled: true, codeEnabled: false, prefill: { mode: 'answer', task: 'Which DB?' }, estimate: vi.fn().mockResolvedValue(null) } as never,
      global: { mocks: { $t: (k: string) => k }, directives: { truncate: {} } },
    })
    await flushPromises()
  }
  const addButton = () => document.querySelector<HTMLButtonElement>('.arena-start-card .add')
  const ids = () => [...document.querySelectorAll('.arena-start-card .cid')].map((e) => e.textContent)
  async function addUntil(n: number): Promise<void> {
    while (ids().length < n && addButton()) {
      addButton()!.click()
      await flushPromises()
    }
  }

  it('stops adding at 8 by default', async () => {
    await open()
    await addUntil(20)
    expect(ids()).toEqual(['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H'])
    expect(addButton()).toBeNull()
  })

  it('with no limit goes past the old four and the default eight', async () => {
    setArenaMaxCandidates(0)
    await open()
    await addUntil(10)
    expect(ids()).toHaveLength(10)
    expect(ids().at(-1)).toBe('J')
    expect(addButton()).not.toBeNull()
  })

  it('labels candidates past Z with two letters', () => {
    expect([0, 25, 26, 27, 51, 52].map(arenaCandidateId)).toEqual(['A', 'Z', 'AA', 'AB', 'AZ', 'BA'])
  })
})
