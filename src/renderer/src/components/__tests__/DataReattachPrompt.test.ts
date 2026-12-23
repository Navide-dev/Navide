// @vitest-environment happy-dom
// The launch prompt to reattach the original data after a separate-data
// version. Pinned: nothing shows without the bridge, when nothing can be
// reattached, or once "Later" was pressed this launch; "Later" in one window
// closes the card in every window; reattaching says Navide restarts, and from
// the press until it quits no window can start a second one; a failure says
// the current data was not changed.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import DataReattachPrompt from '../DataReattachPrompt.vue'
import type { DataReattachResult, DataReattachState, VersionsBridge } from '../../../../shared/releaseCatalog'

type Win = { agentTeam?: { versions?: Partial<VersionsBridge> } }

/** One main process shared by every window: keeps the state, broadcasts changes. */
function fakeMain(initial: DataReattachState, reattachResult: DataReattachResult = { ok: true }) {
  let state = initial
  const listeners = new Set<(s: DataReattachState) => void>()
  const broadcast = (): void => listeners.forEach((cb) => cb(state))
  const versions: Partial<VersionsBridge> = {
    getReattachState: async () => state,
    dismissReattachPrompt: vi.fn(async () => {
      state = { ...state, promptDismissed: true }
      broadcast()
    }),
    // Like main: reply first, broadcast reattachPending a moment later, then quit.
    reattachData: vi.fn(async () => {
      if (reattachResult.ok) {
        state = { ...state, reattachPending: true }
        setTimeout(broadcast, 0)
      }
      return reattachResult
    }),
    onReattachStateChanged: (cb) => {
      listeners.add(cb)
      return () => listeners.delete(cb)
    },
  }
  ;(window as Win).agentTeam = { versions }
  return { versions, listeners }
}

async function mountWindow() {
  i18n.global.locale.value = 'en-US'
  const w = mount(DataReattachPrompt, { global: { plugins: [i18n] } })
  await flushPromises()
  return w
}

const card = '[data-testid="reattach-prompt"]'
const AVAILABLE: DataReattachState = { available: true, promptDismissed: false, separatedVersion: '0.2.13' }

afterEach(() => {
  ;(window as Win).agentTeam = undefined
})

describe('DataReattachPrompt', () => {
  it('stays hidden without the bridge, with nothing to reattach, or once dismissed this launch', async () => {
    expect((await mountWindow()).find(card).exists()).toBe(false)
    fakeMain({ available: false, promptDismissed: false })
    expect((await mountWindow()).find(card).exists()).toBe(false)
    fakeMain({ ...AVAILABLE, promptDismissed: true })
    expect((await mountWindow()).find(card).exists()).toBe(false)
  })

  it('"Later" in one window closes the card in every window, without reattaching', async () => {
    const { versions } = fakeMain(AVAILABLE)
    const first = await mountWindow()
    const second = await mountWindow()
    expect(first.get(card).text()).toContain('0.2.13')
    expect(second.find(card).exists()).toBe(true)
    await first.get('[data-testid="reattach-prompt-later"]').trigger('click')
    await flushPromises()
    expect(versions.dismissReattachPrompt).toHaveBeenCalledTimes(1)
    expect(first.find(card).exists()).toBe(false)
    expect(second.find(card).exists()).toBe(false)
    expect(versions.reattachData).not.toHaveBeenCalled()
  })

  it('reattaching says Navide restarts and turns every window\'s buttons off until it quits', async () => {
    const { versions } = fakeMain(AVAILABLE, { ok: true, keptSeparatePath: '/tmp/kept' })
    const first = await mountWindow()
    const second = await mountWindow()
    expect(first.get('[data-testid="reattach-prompt-restart"]').text()).toContain('Navide restarts to reattach your data')
    await first.get('[data-testid="reattach-prompt-ok"]').trigger('click')
    await first.get('[data-testid="reattach-prompt-ok"]').trigger('click')
    await flushPromises()
    await new Promise((r) => setTimeout(r, 0))
    await flushPromises()
    expect(first.text()).not.toContain('is back')
    for (const w of [first, second]) {
      expect(w.get('[data-testid="reattach-prompt-ok"]').attributes('disabled')).toBeDefined()
      expect(w.get('[data-testid="reattach-prompt-later"]').attributes('disabled')).toBeDefined()
    }
    await second.get('[data-testid="reattach-prompt-ok"]').trigger('click')
    expect(versions.reattachData).toHaveBeenCalledTimes(1)
  })

  it('says nothing changed when reattaching fails, and keeps the offer open', async () => {
    fakeMain(AVAILABLE, { ok: false, error: 'x' })
    const w = await mountWindow()
    await w.get('[data-testid="reattach-prompt-ok"]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('Your current data was not changed')
    expect(w.get('[data-testid="reattach-prompt-ok"]').attributes('disabled')).toBeUndefined()
  })

  it('only turns its buttons off when another window got there first', async () => {
    fakeMain(AVAILABLE, { ok: false, error: 'busy' })
    const w = await mountWindow()
    await w.get('[data-testid="reattach-prompt-ok"]').trigger('click')
    await flushPromises()
    expect(w.text()).not.toContain("Couldn't reattach")
    expect(w.get('[data-testid="reattach-prompt-ok"]').attributes('disabled')).toBeDefined()
  })

  it('stops listening when the window unmounts', async () => {
    const { listeners } = fakeMain(AVAILABLE)
    const w = await mountWindow()
    expect(listeners.size).toBe(1)
    w.unmount()
    expect(listeners.size).toBe(0)
  })
})
