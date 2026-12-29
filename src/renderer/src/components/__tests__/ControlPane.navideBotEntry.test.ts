// @vitest-environment happy-dom
// The ＋ menu's "Navide bot" entry (plan navide-bot-0-2-51_4cb970): first in
// the menu, it opens the one Create Navide bot dialog in the menu's workspace,
// and the dialog's body spawn reaches App through ControlPane's own 'spawn'.
import { describe, it, expect, afterEach, beforeEach } from 'vitest'
import { flushPromises, shallowMount, type VueWrapper } from '@vue/test-utils'
import ControlPane from '../ControlPane.vue'
import { _resetRegistry } from '@navide/plugin-ui/shared/testing'
import { resetCommandersForTest, useCommanders } from '../../composables/useCommanders'
import { fakeBackend } from '../../composables/__tests__/commanderFixtures'

const WS = '/Users/me/Desktop/Agent-Team'
const OTHER_WS = '/Users/me/Desktop/navide-web'

function workspaceRow(path: string, isCurrent: boolean) {
  return {
    path, label: path.split('/').pop(), displayPath: path, isCurrent, collapsed: false,
    count: 1, paneIds: [], lineage: [], groups: [{ id: '', name: '', rows: [] }], remote: [],
  }
}

function mountPane(headingPath = WS, backend = fakeBackend({
  'commander.list': { commanders: [] },
  'cli_profiles.list': { profiles: [{ id: 'acc-2', agentKey: 'claude', name: 'Work' }] },
})): VueWrapper {
  sessionStorage.setItem('agentTeam.sidebarTab', 'agents')
  return shallowMount(ControlPane as never, {
    attachTo: document.body,
    props: {
      backendStatus: 'connected',
      backendUrl: '',
      backend,
      agentSpecs: [{ agentKey: 'claude', label: 'Claude Code' }, { agentKey: 'terminal', label: 'Terminal' }],
      roles: [],
      stages: [],
      panes: [{ id: 'p1', agentLabel: 'Claude', agentKey: 'claude', status: 'running', command: 'claude', origin: 'manual', workspacePath: WS }],
      pipeline: { state: 'idle' },
      yoloEnabled: false,
      analyzerModel: '',
      analyzerStatus: { available: false, version: '', defaultModel: '', models: [], benchmarkResults: [] },
      autoAnswerEnabled: false,
      workspace: WS,
      existingProject: null,
      workspaces: [workspaceRow(headingPath, true)],
    } as never,
    global: { mocks: { $t: (key: string) => key } },
  })
}

describe('ControlPane – Navide bot in the ＋ menu', () => {
  let wrapper: VueWrapper

  beforeEach(() => _resetRegistry())
  afterEach(() => {
    wrapper?.unmount()
    sessionStorage.clear()
    resetCommandersForTest()
    _resetRegistry()
  })

  it('is a card at the top of the menu, above the CLIs', async () => {
    // plan_0946ef ("C＋D"): the heading-plus-row became one card.
    wrapper = mountPane()
    await wrapper.find('.ws-add').trigger('click')
    const card = wrapper.find('.ws-add-menu').element.firstElementChild as HTMLElement
    expect(card.tagName).toBe('BUTTON')
    expect(card.dataset.testid).toBe('add-menu-navide-bot')
    expect(card.dataset.section).toBe('bot')
    expect(card.classList.contains('ws-add-botcard')).toBe(true)
    expect(card.textContent).toContain('commander.create.title')
    expect(card.textContent).toContain('label.add-menu-bot-hint')
    // A divider, then straight into the CLI block: the menu has no role picker.
    expect(card.nextElementSibling?.classList.contains('ws-add-div')).toBe(true)
    expect(card.nextElementSibling?.nextElementSibling?.classList.contains('ws-add-scroll')).toBe(true)
    // Every existing entry is still there, below it.
    expect(wrapper.find('.ws-add-menu select').exists()).toBe(false)
    expect(wrapper.findAll('.ws-add-tile .ws-add-tile-n').map((o) => o.text())).toEqual(['Claude Code'])
    expect(wrapper.find('.ws-add-card').exists()).toBe(true)
  })

  it('opens the Create Navide bot dialog and closes the menu', async () => {
    wrapper = mountPane()
    await wrapper.find('.ws-add').trigger('click')
    await wrapper.find('[data-testid="add-menu-navide-bot"]').trigger('click')
    expect(useCommanders().createOpen.value).toBe(true)
    expect(useCommanders().createPaneId.value).toBe('')
    expect(wrapper.find('.ws-add-menu').exists()).toBe(false)
  })

  it('hands the dialog the workspace whose ＋ opened it, and the CLI accounts by id and name', async () => {
    // The heading's workspace differs from the window's, as when the menu is
    // opened on another project's heading.
    wrapper = mountPane(OTHER_WS)
    await flushPromises()
    await wrapper.find('.ws-add').trigger('click')
    await wrapper.find('[data-testid="add-menu-navide-bot"]').trigger('click')
    const dialog = wrapper.findComponent({ name: 'CommanderCreateDialog' })
    expect(dialog.props('defaultWorkspace')).toBe(OTHER_WS)
    const load = dialog.props('loadAccounts') as () => Promise<unknown>
    expect(await load()).toEqual([{ id: 'acc-2', agentKey: 'claude', name: 'Work' }])

    useCommanders().createOpen.value = false
    await flushPromises()
    expect(dialog.props('defaultWorkspace')).toBe(WS)
  })

  it("forwards the dialog's body spawn as its own spawn", async () => {
    wrapper = mountPane()
    const payload = { agentKey: 'claude', roleKey: '', stageId: '', workspacePath: WS, customName: 'Release bot' }
    wrapper.findComponent({ name: 'CommanderCreateDialog' }).vm.$emit('spawn', payload)
    expect(wrapper.emitted('spawn')?.[0]).toEqual([payload, true])
  })
})
