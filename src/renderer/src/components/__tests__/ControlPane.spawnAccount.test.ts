// @vitest-environment happy-dom
import { describe, it, expect, afterEach, vi } from 'vitest'
import { shallowMount, type VueWrapper } from '@vue/test-utils'
import ControlPane from '../ControlPane.vue'

// The Account choice when opening a pane, in the ＋ menu and the Manual spawn
// dialog. A pick rides on the spawn payload as `profileId` for that one pane;
// nothing picked leaves the payload exactly as before.

const specs = [
  { agentKey: 'claude', label: 'Claude Code' },
  { agentKey: 'codex', label: 'Codex CLI' },
  { agentKey: 'gemini', label: 'Gemini CLI' },
  { agentKey: 'terminal', label: 'Terminal' },
]

const profiles = [
  { id: 'login-dir', agentKey: 'claude', name: 'Work', createdAt: '' },
  { id: 'login-nodir', agentKey: 'claude', name: 'Old', createdAt: '' },
  { id: 'key-1', agentKey: 'claude', name: 'Test key', createdAt: '', authKind: 'api-key', last4: 'abcd' },
  { id: 'codex-key', agentKey: 'codex', name: 'Codex key', createdAt: '', authKind: 'api-key', last4: 'wxyz' },
  { id: 'gemini-key', agentKey: 'gemini', name: 'Gemini key', createdAt: '', authKind: 'api-key', last4: 'qrst' },
]

const cliProfiles = {
  profilesForAgent: (agentKey: string) => profiles.filter((p) => p.agentKey === agentKey),
  accountDirFor: (_agentKey: string, id: string | null | undefined) =>
    id === 'login-dir' || id === 'key-1' ? { signedIn: true } : null,
  identityFor: () => null,
  findProfile: (id: string | null | undefined) => profiles.find((p) => p.id === id),
  // As cli_profiles.list declares it; gemini's key reaches every pane.
  apiKeyAgents: {
    value: {
      claude: { method: 'helper', available: true, readableByOtherPrograms: false, perPane: true },
      codex: { method: 'config-file', available: true, readableByOtherPrograms: false, perPane: true },
      gemini: { method: 'env', available: true, readableByOtherPrograms: true, perPane: false },
    },
  },
}

const workspaceRow = {
  path: '/Users/me/Desktop/Agent-Team',
  label: 'Agent-Team',
  displayPath: '~/Desktop/Agent-Team',
  isCurrent: true,
  collapsed: false,
  count: 0,
  paneIds: [],
  lineage: [],
  groups: [{ id: '', name: '', rows: [] }],
  remote: [],
}

function mountWith(extra: Record<string, unknown> = {}): VueWrapper {
  sessionStorage.setItem('agentTeam.sidebarTab', 'agents')
  return shallowMount(ControlPane as never, {
    attachTo: document.body,
    props: {
      backendStatus: 'connected',
      backendUrl: '',
      backend: { send: vi.fn().mockResolvedValue({ payload: { deps: [] } }) },
      agentSpecs: specs,
      roles: [],
      stages: [],
      panes: [],
      pipeline: { state: 'idle' },
      yoloEnabled: false,
      analyzerModel: '',
      analyzerStatus: { available: false, version: '', defaultModel: '', models: [], benchmarkResults: [] },
      autoAnswerEnabled: false,
      workspace: '/Users/me/Desktop/Agent-Team',
      existingProject: null,
      workspaces: [workspaceRow],
      cliProfiles,
      ...extra,
    } as never,
    global: { mocks: { $t: (key: string, params?: Record<string, string>) => (params?.name ? `${key}:${params.name}` : key) } },
  })
}

async function openMenu(wrapper: VueWrapper): Promise<void> {
  await wrapper.find('.ws-add').trigger('click')
}

async function openDialog(wrapper: VueWrapper): Promise<void> {
  await openMenu(wrapper)
  await wrapper.find('.ws-add-card').trigger('click')
}

const lastSpawn = (w: VueWrapper) => {
  const all = w.emitted('spawn') ?? []
  return all[all.length - 1]?.[0] as Record<string, unknown>
}

describe('ControlPane – Account when opening a pane', () => {
  let wrapper: VueWrapper
  afterEach(() => {
    wrapper?.unmount()
    localStorage.clear()
    sessionStorage.clear()
  })

  it('offers following, signed-in account dirs and per-pane keys only', async () => {
    wrapper = mountWith()
    await openMenu(wrapper)
    const options = wrapper.findAll('[data-testid="add-menu-account"] option')
    expect(options.map((o) => o.attributes('value'))).toEqual(['', 'login-dir', 'key-1'])
    expect(options[2].text()).toBe('spawn.account.key-option:Test key')
  })

  it('carries the menu pick for that one pane, then follows again', async () => {
    wrapper = mountWith()
    await openMenu(wrapper)
    await wrapper.find('[data-testid="add-menu-account"] select').setValue('key-1')
    await wrapper.findAll('.ws-add-tile').find((t) => t.attributes('data-agent') === 'claude')!.trigger('click')
    expect(lastSpawn(wrapper)).toMatchObject({ agentKey: 'claude', profileId: 'key-1' })

    await openMenu(wrapper)
    expect((wrapper.find('[data-testid="add-menu-account"] select').element as HTMLSelectElement).value).toBe('')
    await wrapper.findAll('.ws-add-tile').find((t) => t.attributes('data-agent') === 'claude')!.trigger('click')
    expect(lastSpawn(wrapper).profileId).toBeUndefined()
  })

  it('does not carry a pick over to another CLI', async () => {
    wrapper = mountWith()
    await openMenu(wrapper)
    await wrapper.find('[data-testid="add-menu-account"] select').setValue('key-1')
    await wrapper.findAll('.ws-add-tile').find((t) => t.attributes('data-agent') === 'codex')!.trigger('click')
    expect(lastSpawn(wrapper)).toMatchObject({ agentKey: 'codex' })
    expect(lastSpawn(wrapper).profileId).toBeUndefined()
  })

  it('offers a key of any CLI the backend says takes it per pane', async () => {
    wrapper = mountWith()
    await openDialog(wrapper)
    await wrapper.findAll('.spawn-card--modal select')[0].setValue('codex')
    await wrapper.find('[data-testid="spawn-account"] select').setValue('codex-key')
    await wrapper.find('.spawn-card--modal button.primary').trigger('click')
    expect(lastSpawn(wrapper)).toMatchObject({ agentKey: 'codex', profileId: 'codex-key' })
  })

  it('offers no key that would reach every pane, nor one not available here', async () => {
    wrapper = mountWith()
    await openDialog(wrapper)
    await wrapper.findAll('.spawn-card--modal select')[0].setValue('gemini')
    expect(wrapper.find('[data-testid="spawn-account"]').exists()).toBe(false)
    wrapper.unmount()
    const off = { ...cliProfiles, apiKeyAgents: { value: { codex: { ...cliProfiles.apiKeyAgents.value.codex, available: false } } } }
    wrapper = mountWith({ cliProfiles: off })
    await openDialog(wrapper)
    await wrapper.findAll('.spawn-card--modal select')[0].setValue('codex')
    expect(wrapper.find('[data-testid="spawn-account"]').exists()).toBe(false)
  })

  it('carries the dialog pick on the spawn payload', async () => {
    wrapper = mountWith()
    await openDialog(wrapper)
    await wrapper.find('[data-testid="spawn-account"] select').setValue('login-dir')
    await wrapper.find('.spawn-card--modal button.primary').trigger('click')
    expect(lastSpawn(wrapper)).toMatchObject({ agentKey: 'claude', profileId: 'login-dir' })
  })

  it('hides the row for a CLI with nothing to choose', async () => {
    wrapper = mountWith()
    await openDialog(wrapper)
    await wrapper.findAll('.spawn-card--modal select')[0].setValue('terminal')
    expect(wrapper.find('[data-testid="spawn-account"]').exists()).toBe(false)
  })

  it('shows no row without account data', async () => {
    wrapper = mountWith({ cliProfiles: undefined })
    await openMenu(wrapper)
    expect(wrapper.find('[data-testid="add-menu-account"]').exists()).toBe(false)
  })
})
