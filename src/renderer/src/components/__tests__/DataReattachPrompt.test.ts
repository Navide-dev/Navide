// @vitest-environment happy-dom
// The launch prompt to reattach the original data after a separate-data
// version. Pinned: nothing shows without the bridge or when nothing can be
// reattached; "Later" only closes the card; reattaching calls the bridge and
// confirms, and a failure says the current data was not changed.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import DataReattachPrompt from '../DataReattachPrompt.vue'
import type { VersionsBridge } from '../../../../shared/releaseCatalog'

type Win = { agentTeam?: { versions?: Partial<VersionsBridge> } }

function setBridge(versions: Partial<VersionsBridge> | undefined): void {
  ;(window as Win).agentTeam = versions ? { versions } : undefined
}

async function mountPrompt() {
  i18n.global.locale.value = 'en-US'
  const w = mount(DataReattachPrompt, { global: { plugins: [i18n] } })
  await flushPromises()
  return w
}

afterEach(() => setBridge(undefined))

describe('DataReattachPrompt', () => {
  it('stays hidden without the bridge or when nothing can be reattached', async () => {
    expect((await mountPrompt()).find('[data-testid="reattach-prompt"]').exists()).toBe(false)
    setBridge({ getReattachState: async () => ({ available: false }) })
    expect((await mountPrompt()).find('[data-testid="reattach-prompt"]').exists()).toBe(false)
  })

  it('"Later" closes the card without reattaching', async () => {
    const reattachData = vi.fn(async () => ({ ok: true }))
    setBridge({ getReattachState: async () => ({ available: true, separatedVersion: '0.2.13' }), reattachData })
    const w = await mountPrompt()
    expect(w.get('[data-testid="reattach-prompt"]').text()).toContain('0.2.13')
    await w.get('[data-testid="reattach-prompt-later"]').trigger('click')
    expect(w.find('[data-testid="reattach-prompt"]').exists()).toBe(false)
    expect(reattachData).not.toHaveBeenCalled()
  })

  it('reattaches and confirms, or says nothing changed when it fails', async () => {
    const reattachData = vi.fn(async () => ({ ok: false, error: 'x' }))
    setBridge({ getReattachState: async () => ({ available: true, separatedVersion: '0.2.13' }), reattachData })
    const w = await mountPrompt()
    await w.get('[data-testid="reattach-prompt-ok"]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('Your current data was not changed')
    reattachData.mockResolvedValueOnce({ ok: true, keptSeparatePath: '/tmp/kept' } as never)
    await w.get('[data-testid="reattach-prompt-ok"]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('Your original data is back')
    await w.get('[data-testid="reattach-prompt-close"]').trigger('click')
    expect(w.find('[data-testid="reattach-prompt"]').exists()).toBe(false)
  })
})
