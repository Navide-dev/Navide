// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { shallowMount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import ControlPane from '../ControlPane.vue'
import { setAcpEnabled, useAcpPrefs } from '../../composables/useAcpPrefs'

// Settings → CLI Agents → ACP (experimental). Off (the default) the ＋ menu is
// exactly what it was; on, its Agents block gains "Claude Code (ACP)", which
// asks App.vue for an ACP pane (spawn-acp) — or the adapter's guided install
// while it is missing — and never emits a terminal spawn.

const specs = [
  { agentKey: 'claude', label: 'Claude Code' },
  { agentKey: 'codex', label: 'Codex' },
  { agentKey: 'terminal', label: 'Terminal' },
]

const workspaceRow = {
  path: '/Users/me/Desktop/Agent-Team',
  label: 'Agent-Team',
  displayPath: '~/Desktop/Agent-Team',
  isCurrent: true,
  collapsed: false,
  count: 1, paneIds: [],
  lineage: [],
  groups: [{ id: '', name: '', rows: [] }],
  remote: [],
}

function mountWith(missing: string[] = [], agentSpecs = specs): VueWrapper {
  sessionStorage.setItem('agentTeam.sidebarTab', 'agents')
  return shallowMount(ControlPane as never, {
    attachTo: document.body,
    props: {
      backendStatus: 'connected',
      backendUrl: '',
      backend: {
        send: vi.fn().mockResolvedValue({
          payload: { deps: missing.map((id) => ({ id, group: 'agent_cli', status: 'missing' })) },
        }),
      },
      agentSpecs,
      roles: [],
      stages: [],
      panes: [{ id: 'p1', agentLabel: 'Claude', status: 'running', command: 'claude', origin: 'manual', isMinimized: false, isCommander: false }],
      pipeline: { state: 'idle' },
      yoloEnabled: false,
      analyzerModel: '',
      analyzerStatus: { available: false, version: '', defaultModel: '', models: [], benchmarkResults: [] },
      autoAnswerEnabled: false,
      workspace: '/Users/me/Desktop/Agent-Team',
      existingProject: null,
      workspaces: [workspaceRow],
    } as never,
    global: { mocks: { $t: (key: string, args?: Record<string, unknown>) => (args?.label ? `${key}:${args.label}` : key) } },
  })
}

async function openMenu(wrapper: VueWrapper): Promise<void> {
  await wrapper.find('.ws-add').trigger('click')
}

/** The roster's rows; the CLI grid's tiles each count as one row (by name,
 *  with ✓ on the default), and the search box above them is left out. */
function menuRows(wrapper: VueWrapper): string[] {
  return wrapper.findAll('.ws-add-scroll > *').flatMap((el) =>
    el.classes().includes('ws-add-search') ? []
      : el.classes().includes('ws-add-grid')
        ? el.findAll('.ws-add-tile').map((t) => `cli: ${t.find('.ws-add-ck').text()}${t.find('.ws-add-tile-n').text()}`)
        : el.classes().includes('ws-add-sec') ? [`# ${el.text()}`] : [`${el.attributes('data-section')}: ${el.text()}`],
  )
}

describe('ControlPane – the ＋ menu ACP entry', () => {
  let wrapper: VueWrapper
  afterEach(() => {
    wrapper?.unmount()
    setAcpEnabled(false)
  })

  it('is off by default, and off the menu is the CLI block alone', async () => {
    expect(useAcpPrefs().acpEnabled.value).toBe(false)
    wrapper = mountWith()
    await openMenu(wrapper)
    expect(wrapper.find('[data-testid="add-menu-acp"]').exists()).toBe(false)
    expect(menuRows(wrapper)).toEqual(['# label.add-menu-cli', 'cli: ✓Claude Code', 'cli: Codex'])
  })

  it('on, the Agents block offers Claude Code over ACP and it asks for an ACP pane', async () => {
    setAcpEnabled(true)
    wrapper = mountWith()
    await openMenu(wrapper)
    const rows = menuRows(wrapper)
    expect(rows.slice(0, 3)).toEqual(['# label.add-menu-cli', 'cli: ✓Claude Code', 'cli: Codex'])
    expect(rows[3]).toBe('# label.add-menu-agents')
    // Claude Code (ACP), and Gemini CLI, which is ACP-only and needs no spec here.
    expect(rows).toHaveLength(6)
    expect(rows[5]).toContain('Gemini CLI')
    const acp = wrapper.find('[data-testid="add-menu-acp"]')
    expect(acp.text()).toContain('Claude Code')
    expect(acp.text()).toContain('ACP')
    await acp.trigger('click')
    await nextTick()
    expect(wrapper.emitted('spawn')).toBeUndefined()
    expect(wrapper.emitted('spawn-acp')?.[0]?.[0]).toMatchObject({
      agentKey: 'claude', stageId: '', workspacePath: '/Users/me/Desktop/Agent-Team',
    })
    expect(wrapper.emitted('spawn-acp')?.[0]?.[1]).toBe(true) // by hand
  })

  it('on, with the adapter missing, it offers the guided install instead', async () => {
    setAcpEnabled(true)
    wrapper = mountWith(['claude-acp'])
    await openMenu(wrapper)
    await vi.waitFor(() => expect(wrapper.find('[data-testid="add-menu-acp"]').text()).toContain('label.agent-not-installed'))
    await wrapper.find('[data-testid="add-menu-acp"]').trigger('click')
    await vi.waitFor(() => expect(wrapper.emitted('install-cli')).toBeTruthy())
    expect(wrapper.emitted('install-cli')?.[0]?.[0]).toMatchObject({ agentKey: 'claude-acp' })
    expect(wrapper.emitted('spawn-acp')).toBeUndefined()
    expect(wrapper.emitted('spawn')).toBeUndefined()
  })

  // A CLI that speaks ACP itself: its row needs the CLI installed, not an adapter.
  it.each([
    { agentKey: 'opencode', label: 'OpenCode' },
    { agentKey: 'copilot', label: 'GitHub Copilot' },
    // ACP-only (lib/acpOnlyAgents): not in agentSpecs, its label comes from there.
    { agentKey: 'gemini', label: 'Gemini CLI', acpOnly: true },
  ])('on, $label is offered over ACP and, missing, offers its own install', async (cli) => {
    setAcpEnabled(true)
    const withCli = cli.acpOnly ? specs : [...specs, { agentKey: cli.agentKey, label: cli.label }]
    wrapper = mountWith([], withCli)
    await openMenu(wrapper)
    const row = wrapper.findAll('[data-testid="add-menu-acp"]').find((r) => r.text().includes(cli.label))!
    expect(row.text()).toContain('ACP')
    await row.trigger('click')
    await vi.waitFor(() => expect(wrapper.emitted('spawn-acp')).toBeTruthy())
    expect(wrapper.emitted('spawn-acp')?.[0]?.[0]).toMatchObject({ agentKey: cli.agentKey })
    wrapper.unmount()

    wrapper = mountWith([cli.agentKey], withCli)
    await openMenu(wrapper)
    const missing = wrapper.findAll('[data-testid="add-menu-acp"]').find((r) => r.text().includes(cli.label))!
    await missing.trigger('click')
    await vi.waitFor(() => expect(wrapper.emitted('install-cli')).toBeTruthy())
    expect(wrapper.emitted('install-cli')?.[0]?.[0]).toMatchObject({ agentKey: cli.agentKey })
    expect(wrapper.emitted('spawn-acp')).toBeUndefined()
    expect(wrapper.emitted('spawn')).toBeUndefined()
  })
})
