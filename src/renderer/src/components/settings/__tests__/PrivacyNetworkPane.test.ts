// @vitest-environment happy-dom
// Settings → System → Privacy & network: the opt-in switches only turn on
// through the consent dialog, turning off asks whether to delete what was
// sent, and the preview shows the backend's body byte for byte.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import PrivacyNetworkPane from '../PrivacyNetworkPane.vue'
import { createMockBackend } from '../../../composables/__tests__/mockBackend'

const BODY = '{\n  "schema": 1,\n  "install_id": "3f9c",\n  "note": "<b>&amp;</b>"\n}'

async function mountPane(
  state: Record<string, unknown> | null = { usage_enabled: false, crash_enabled: false, last_sent: null, delete_pending: false },
  autoCheckRead: 'loading' | 'read' | 'failed' = 'read',
) {
  const mock = createMockBackend()
  if (state) mock.setResponse('telemetry.get', state)
  else mock.setRejection('telemetry.get')
  mock.setResponse('telemetry.preview', { body: BODY, frozen: true })
  const w = mount(PrivacyNetworkPane, {
    props: { backend: mock.backend, autoCheck: true, autoCheckRead },
    // The dialogs teleport to <body>; render them in place so w.find sees them.
    global: { plugins: [i18n], stubs: { teleport: true } },
    attachTo: document.body,
  })
  await flushPromises()
  return { w, mock }
}

const sentTypes = (mock: ReturnType<typeof createMockBackend>): string[] => mock.sent.map((s) => s.type)

afterEach(() => { document.body.innerHTML = '' })

describe('Settings → Privacy & network', () => {
  it('shows the page with both switches off when the backend cannot answer', async () => {
    const { w } = await mountPane(null)
    expect(w.get('[data-testid="privacy-usage-switch"]').attributes('aria-checked')).toBe('false')
    expect(w.get('[data-testid="privacy-crash-switch"]').attributes('aria-checked')).toBe('false')
  })

  it.each([[false, true], [true, false]])('with service_ready %s, says that nothing is sent yet: %s', async (ready, shown) => {
    const { w } = await mountPane({ usage_enabled: true, crash_enabled: false, last_sent: null, delete_pending: false, service_ready: ready })
    expect(w.find('[data-testid="privacy-not-sent-yet"]').exists()).toBe(shown)
    // The switch still shows the choice that was made.
    expect(w.get('[data-testid="privacy-usage-switch"]').attributes('aria-checked')).toBe('true')
  })

  it.each([
    ['consent', false], ['consent', true], ['preview', false], ['preview', true], ['off', false], ['off', true],
  ])('the %s dialog with service_ready %s says that nothing is sent yet only before that', async (dialog, ready) => {
    const { w } = await mountPane({ usage_enabled: dialog === 'off', crash_enabled: false, last_sent: null, delete_pending: false, service_ready: ready })
    await w.get(`[data-testid="${dialog === 'preview' ? 'privacy-usage-preview' : 'privacy-usage-switch'}"]`).trigger('click')
    await flushPromises()
    const notes = w.get(`[data-testid="privacy-dialog-${dialog}"]`).findAll('[data-testid="privacy-dialog-not-sent-yet"]')
    expect(notes.map((n) => n.text())).toEqual(ready ? [] : [i18n.global.t('settings.privacy.not-sent-yet')])
  })

  it('turning a switch on only asks; cancel sends nothing', async () => {
    const { w, mock } = await mountPane()
    await w.get('[data-testid="privacy-usage-switch"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="privacy-dialog-consent"]').exists()).toBe(true)
    expect(sentTypes(mock)).not.toContain('telemetry.set')
    await w.get('[data-testid="privacy-consent-cancel"]').trigger('click')
    expect(sentTypes(mock)).not.toContain('telemetry.set')
  })

  it('agree and turn on sends the switch on', async () => {
    const { w, mock } = await mountPane()
    await w.get('[data-testid="privacy-crash-switch"]').trigger('click')
    await flushPromises()
    await w.get('[data-testid="privacy-consent-agree"]').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'telemetry.set')?.payload).toEqual({ crash_enabled: true })
  })

  it('renders the preview body verbatim as text', async () => {
    const { w, mock } = await mountPane()
    await w.get('[data-testid="privacy-usage-preview"]').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'telemetry.preview')?.payload).toEqual({ kind: 'usage' })
    const pre = w.get('[data-testid="privacy-preview-body"]').element
    expect(pre.tagName).toBe('PRE')
    expect(pre.textContent).toBe(BODY)
    expect(pre.children.length).toBe(0)
  })

  it('turning off applies at once, then asks whether to delete', async () => {
    const { w, mock } = await mountPane({ usage_enabled: true, crash_enabled: false, last_sent: { kind: 'usage', at: 1765670400 }, delete_pending: false })
    await w.get('[data-testid="privacy-usage-switch"]').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'telemetry.set')?.payload).toEqual({ usage_enabled: false })
    expect(w.find('[data-testid="privacy-dialog-off"]').exists()).toBe(true)
    await w.get('[data-testid="privacy-off-delete"]').trigger('click')
    await flushPromises()
    expect(sentTypes(mock)).toContain('telemetry.delete_sent')
  })

  it('keeping the sent data deletes nothing', async () => {
    const { w, mock } = await mountPane({ usage_enabled: false, crash_enabled: true, last_sent: null, delete_pending: false })
    await w.get('[data-testid="privacy-crash-switch"]').trigger('click')
    await flushPromises()
    await w.get('[data-testid="privacy-off-keep"]').trigger('click')
    expect(sentTypes(mock)).not.toContain('telemetry.delete_sent')
  })

  it('cannot delete when nothing was ever sent', async () => {
    const { w } = await mountPane()
    const button = w.get('[data-testid="privacy-delete"]')
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.classes()).not.toContain('nv-btn--danger')
  })

  it.each([[false, 'kept'], [true, 'pending']])('with service_ready %s, a delete that waits reads as %s', async (ready, key) => {
    const { w } = await mountPane({ usage_enabled: false, crash_enabled: false, last_sent: null, delete_pending: true, service_ready: ready })
    expect(w.text()).toContain(i18n.global.t(`settings.privacy.sent.${key}`))
    expect(w.text()).not.toContain(i18n.global.t('settings.privacy.sent.none'))
    expect(w.get('[data-testid="privacy-delete"]').attributes('disabled') === undefined).toBe(ready)
  })

  it('deletes sent data only after confirming', async () => {
    const { w, mock } = await mountPane({ usage_enabled: false, crash_enabled: false, last_sent: { kind: 'usage', at: 1765670400 }, delete_pending: false })
    expect(w.get('[data-testid="privacy-delete"]').classes()).toContain('nv-btn--danger')
    await w.get('[data-testid="privacy-delete"]').trigger('click')
    expect(sentTypes(mock)).not.toContain('telemetry.delete_sent')
    await w.get('[data-testid="privacy-delete-ok"]').trigger('click')
    await flushPromises()
    expect(sentTypes(mock)).toContain('telemetry.delete_sent')
  })

  it('binds the update check to the Updates setting and opens Navide Cloud', async () => {
    const { w } = await mountPane()
    await w.get('[data-testid="privacy-auto-check"]').trigger('click')
    expect(w.emitted('update:autoCheck')?.[0]).toEqual([false])
    await w.get('[data-testid="privacy-open-cloud"]').trigger('click')
    expect(w.emitted('open-cloud')).toHaveLength(1)
  })

  it('never shows the update check as off when its setting cannot be read', async () => {
    const loading = (await mountPane(undefined, 'loading')).w
    expect(loading.find('[data-testid="privacy-auto-check"]').exists()).toBe(false)
    expect(loading.find('[data-testid="privacy-auto-check-unknown"]').exists()).toBe(false)
    loading.unmount()
    const failed = (await mountPane(undefined, 'failed')).w
    expect(failed.find('[data-testid="privacy-auto-check"]').exists()).toBe(false)
    expect(failed.get('[data-testid="privacy-auto-check-unknown"]').text()).toBe(i18n.global.t('settings.privacy.unknown'))
  })

  it('shows the trust refresh switch only once main answered with a real value', async () => {
    const saved = window.agentTeam
    try {
      window.agentTeam = { trustRefresh: { get: vi.fn().mockResolvedValue(true), set: vi.fn() } } as unknown as typeof window.agentTeam
      const read = (await mountPane()).w
      expect(read.get('[data-testid="privacy-trust-refresh"]').attributes('aria-checked')).toBe('true')
      read.unmount()

      window.agentTeam = { trustRefresh: { get: vi.fn().mockResolvedValue(undefined), set: vi.fn() } } as unknown as typeof window.agentTeam
      const garbled = (await mountPane()).w
      expect(garbled.find('[data-testid="privacy-trust-refresh"]').exists()).toBe(false)
      expect(garbled.find('[data-testid="privacy-trust-refresh-unknown"]').exists()).toBe(true)
      garbled.unmount()

      window.agentTeam = undefined as unknown as typeof window.agentTeam
      const missing = (await mountPane()).w
      expect(missing.find('[data-testid="privacy-trust-refresh"]').exists()).toBe(false)
      expect(missing.find('[data-testid="privacy-trust-refresh-unknown"]').exists()).toBe(true)
    } finally {
      window.agentTeam = saved
    }
  })
})
