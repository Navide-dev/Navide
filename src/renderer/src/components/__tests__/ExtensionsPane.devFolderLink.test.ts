// @vitest-environment happy-dom
// C4: a navide://dev link (navide-plugin dev) only opens the ordinary
// Developer Mode consent for its folder; with Developer Mode off the pane says
// so and leaves the switch to the user.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import ExtensionsPane from '../ExtensionsPane.vue'
import { devFolderLinkRequest, requestDevFolderLink } from '../../devFolderDeepLink'

const FOLDER = '/Users/me/my plugin'

const prepared = {
  id: 'acme.devtodo', version: '0.1.0', trustTier: 'unsigned', sensitive: [], containsBackendExecutable: false,
  requiresConfirmation: true, publisherId: 'acme', requiresPublisherTrust: false, requiresRiskConfirmation: true,
  disclosure: null, scan: null, registry: null, source: 'developer-unpacked', folder: FOLDER,
}

function mockPlugins(enabled: boolean, prepareLinkedFolder = vi.fn().mockResolvedValue({ alreadyLoaded: false, prepared })) {
  const setDeveloperMode = vi.fn()
  ;(window as unknown as Record<string, unknown>).agentTeam = {
    plugins: {
      listInstalled: vi.fn().mockResolvedValue([]),
      listFactoryPackages: vi.fn().mockResolvedValue([]),
      checkUpdates: vi.fn().mockResolvedValue([]),
      listPacks: vi.fn().mockResolvedValue([]),
      disabledStoreStatus: vi.fn().mockResolvedValue({ status: 'ok' }),
      developerMode: vi.fn().mockResolvedValue({ enabled, folders: [] }),
      setDeveloperMode,
      prepareLinkedFolder,
      commitFolderLoad: vi.fn(),
    },
  }
  return { prepareLinkedFolder, setDeveloperMode }
}

describe('ExtensionsPane: a navide://dev link', () => {
  let wrapper: VueWrapper | undefined
  afterEach(() => {
    wrapper?.unmount()
    devFolderLinkRequest.value = null
    delete (window as unknown as Record<string, unknown>).agentTeam
  })

  it('opens the consent dialog, which says a deep link started it and shows the full path', async () => {
    const { prepareLinkedFolder } = mockPlugins(true)
    wrapper = mount(ExtensionsPane, { props: { page: 'developer' }, global: { plugins: [i18n] }, attachTo: document.body })
    await flushPromises()
    requestDevFolderLink({ kind: 'dev-folder', path: FOLDER })
    await flushPromises()
    expect(prepareLinkedFolder).toHaveBeenCalledWith(FOLDER)
    const callout = document.body.querySelector('[data-testid="ext-trust-link-request"]')
    expect(callout?.textContent?.trim()).toBe(i18n.global.t('settings.extensions.developerMode.linkRequest', { folder: FOLDER }))
    // Nothing is committed by the link itself.
    const plugins = (window as unknown as { agentTeam: { plugins: { commitFolderLoad: ReturnType<typeof vi.fn> } } }).agentTeam.plugins
    expect(plugins.commitFolderLoad).not.toHaveBeenCalled()
  })

  it('takes a link that arrived before the pane mounted', async () => {
    const { prepareLinkedFolder } = mockPlugins(true)
    requestDevFolderLink({ kind: 'dev-folder', path: FOLDER })
    wrapper = mount(ExtensionsPane, { props: { page: 'developer' }, global: { plugins: [i18n] }, attachTo: document.body })
    await flushPromises()
    expect(prepareLinkedFolder).toHaveBeenCalledWith(FOLDER)
  })

  it('with Developer Mode off only says so: no folder is described and the switch is not touched', async () => {
    const { prepareLinkedFolder, setDeveloperMode } = mockPlugins(false)
    wrapper = mount(ExtensionsPane, { props: { page: 'plugins' }, global: { plugins: [i18n] } })
    await flushPromises()
    requestDevFolderLink({ kind: 'dev-folder', path: FOLDER })
    await flushPromises()
    const notice = wrapper.get('[data-testid="developer-mode-link-request"]')
    expect(notice.text()).toContain(i18n.global.t('settings.extensions.developerMode.linkNeedsMode', { folder: FOLDER }))
    expect(notice.get('.ext-devmode-link-on').text()).toBe(i18n.global.t('settings.extensions.developerMode.linkTurnOn'))
    expect(prepareLinkedFolder).not.toHaveBeenCalled()
    expect(setDeveloperMode).not.toHaveBeenCalled()
    await notice.get('.ext-devmode-link-dismiss').trigger('click')
    expect(wrapper.find('[data-testid="developer-mode-link-request"]').exists()).toBe(false)
  })

  it('opens no dialog for a folder already loaded with the same permissions', async () => {
    mockPlugins(true, vi.fn().mockResolvedValue({ alreadyLoaded: true, pluginId: 'acme.devtodo' }))
    wrapper = mount(ExtensionsPane, { props: { page: 'developer' }, global: { plugins: [i18n] }, attachTo: document.body })
    await flushPromises()
    requestDevFolderLink({ kind: 'dev-folder', path: FOLDER })
    await flushPromises()
    expect(document.body.querySelector('[data-testid="ext-trust-link-request"]')).toBeNull()
  })
})
