// @vitest-environment happy-dom
// The launch prompt to reattach the original data after a separate-data
// version. Pinned: nothing shows without the bridge, when nothing can be
// reattached, or once "Later" was pressed this launch; "Later" in one window
// closes the card in every window; reattaching confirms in the window that did
// it and closes the others; a failure says the current data was not changed.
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
    reattachData: vi.fn(async () => {
      if (reattachResult.ok) {
        state = { ...state, available: false }
        broadcast()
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

  it('reattaching confirms in that window and closes the others', async () => {
    fakeMain(AVAILABLE, { ok: true, keptSeparatePath: '/tmp/kept' })
    const first = await mountWindow()
    const second = await mountWindow()
    await first.get('[data-testid="reattach-prompt-ok"]').trigger('click')
    await flushPromises()
    expect(first.get(card).text()).toContain('Your original data is back')
    expect(second.find(card).exists()).toBe(false)
    await first.get('[data-testid="reattach-prompt-close"]').trigger('click')
    expect(first.find(card).exists()).toBe(false)
  })

  it('says nothing changed when reattaching fails, and keeps the offer open', async () => {
    fakeMain(AVAILABLE, { ok: false, error: 'x' })
    const w = await mountWindow()
    await w.get('[data-testid="reattach-prompt-ok"]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('Your current data was not changed')
    expect(w.find('[data-testid="reattach-prompt-later"]').exists()).toBe(true)
  })

  it('stops listening when the window unmounts', async () => {
    const { listeners } = fakeMain(AVAILABLE)
    const w = await mountWindow()
    expect(listeners.size).toBe(1)
    w.unmount()
    expect(listeners.size).toBe(0)
  })
})
