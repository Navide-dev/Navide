// @vitest-environment happy-dom
// While an approval is being carried out, its button is disabled and says so
// with a spinner and a short processing label.
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import PluginTrustDialog from '../PluginTrustDialog.vue'

const prepared = {
  id: 'acme.todo', version: '1.0.0', trustTier: 'signed-verified', sensitive: [], containsBackendExecutable: false,
  requiresConfirmation: true, publisherId: 'acme', requiresPublisherTrust: true, requiresRiskConfirmation: true,
  disclosure: null, scan: null, registry: null, source: 'marketplace', replaces: { source: 'local-unsigned', version: '0.9.0' },
}

function render(step: 'replace' | 'publisher' | 'risk', busy: boolean) {
  return mount(PluginTrustDialog, {
    props: { pending: { label: 'acme.todo', prepared }, step, busy } as never,
    global: { plugins: [i18n] },
    attachTo: document.body,
  })
}

afterEach(() => {
  document.body.innerHTML = ''
})

describe('PluginTrustDialog while an approval is being carried out', () => {
  it.each([
    ['replace', '.ext-confirm-replace', 'settings.extensions.localInstall.confirmReplace'],
    ['publisher', '.ext-confirm-publisher', 'settings.extensions.trust.confirmPublisher'],
    ['risk', '.ext-confirm-risk', 'settings.extensions.trust.confirmInstall'],
  ] as const)('%s: disabled with a spinner and the processing label, back to its label after', (step, selector, label) => {
    const busy = render(step, true)
    const button = busy.get(selector)
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.find('.ext-busy-spinner').exists()).toBe(true)
    expect(button.text()).toBe(i18n.global.t('label.processing'))
    busy.unmount()
    const idle = render(step, false)
    const again = idle.get(selector)
    expect(again.attributes('disabled')).toBeUndefined()
    expect(again.find('.ext-busy-spinner').exists()).toBe(false)
    expect(again.text()).toBe(i18n.global.t(label))
    idle.unmount()
  })
})
