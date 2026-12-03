// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import { registerCommand } from '@navide/plugin-ui/shared'
import MiniIdeRecoveryPanel, { type MiniIdeUnavailableNotice } from '../MiniIdeRecoveryPanel.vue'

let originalAgentTeam: typeof window.agentTeam

beforeEach(() => {
  originalAgentTeam = window.agentTeam
  i18n.global.locale.value = 'en-US'
})

afterEach(() => {
  window.agentTeam = originalAgentTeam
})

function withBridge(bridge: Record<string, unknown>): void {
  window.agentTeam = bridge as unknown as typeof window.agentTeam
}

function mountPanel(notice: Partial<MiniIdeUnavailableNotice> = {}) {
  return mount(MiniIdeRecoveryPanel, {
    props: { notice: { kind: 'file', reason: 'activation timed out', storage: false, requestId: 'req-1', ...notice } },
    global: { plugins: [i18n] },
    attachTo: document.body,
  })
}

describe('MiniIdeRecoveryPanel', () => {
  it('says what could not open and why', () => {
    withBridge({})
    const wrapper = mountPanel()
    expect(wrapper.text()).toContain('Mini-IDE could not start')
    expect(wrapper.text()).toContain('The file could not be opened because the Mini-IDE is unavailable.')
    expect(wrapper.get('[data-mini-ide-recovery-reason]').text()).toBe('Reason: activation timed out')
    wrapper.unmount()
  })

  it('offers the storage repair only for a storage failure', () => {
    withBridge({})
    const plain = mountPanel()
    expect(plain.find('[data-mini-ide-repair]').exists()).toBe(false)
    plain.unmount()
    const storage = mountPanel({ storage: true, reason: 'mini-ide storage unavailable' })
    expect(storage.find('[data-mini-ide-repair]').exists()).toBe(true)
    storage.unmount()
  })

  it('closes after a retry that opened the Mini-IDE', async () => {
    const retryMiniIdeV2 = vi.fn(async () => ({ ok: true }))
    withBridge({ retryMiniIdeV2 })
    const wrapper = mountPanel()
    await wrapper.get('[data-mini-ide-retry]').trigger('click')
    await flushPromises()
    expect(retryMiniIdeV2).toHaveBeenCalledWith('req-1')
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()
  })

  it('stays open and shows why a retry failed', async () => {
    withBridge({ retryMiniIdeV2: vi.fn(async () => ({ ok: false, reason: 'no attempt left this session' })) })
    const wrapper = mountPanel()
    await wrapper.get('[data-mini-ide-retry]').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(wrapper.get('[data-mini-ide-retry-error]').text()).toContain('no attempt left this session')
    wrapper.unmount()
  })

  it('reports a repaired and a clean storage record', async () => {
    const repairMiniIdeStorageRecord = vi.fn()
      .mockResolvedValueOnce({ ok: true, repaired: true })
      .mockResolvedValueOnce({ ok: true, repaired: false })
    withBridge({ repairMiniIdeStorageRecord })
    const wrapper = mountPanel({ storage: true })
    await wrapper.get('[data-mini-ide-repair]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-mini-ide-repair-message]').text()).toContain('Storage record repaired')
    await wrapper.get('[data-mini-ide-repair]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-mini-ide-repair-message]').text()).toContain('nothing to repair')
    wrapper.unmount()
  })

  it('opens the Mini-IDE page in Navide Marketplace to reinstall', async () => {
    withBridge({})
    const openMarketplace = vi.fn()
    registerCommand('ui.plugins.openMarketplace', openMarketplace)
    const wrapper = mountPanel()
    await wrapper.get('[data-mini-ide-reinstall]').trigger('click')
    await flushPromises()
    expect(openMarketplace).toHaveBeenCalledWith({ id: 'navide.mini-ide' })
    // The panel gets out of the Marketplace page's way.
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()
  })

  it('offers no Retry when the Host has no open to repeat', () => {
    withBridge({ retryMiniIdeV2: vi.fn() })
    const wrapper = mountPanel({ kind: 'bare', requestId: undefined })
    expect(wrapper.find('[data-mini-ide-retry]').exists()).toBe(false)
    expect(wrapper.find('[data-mini-ide-reinstall]').exists()).toBe(true)
    wrapper.unmount()
  })
})
