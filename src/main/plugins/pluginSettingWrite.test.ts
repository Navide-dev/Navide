import { describe, expect, it, vi } from 'vitest'
import { agentInitiatorFor } from './pluginAgentAction'
import { HOST_USER_INITIATOR } from './pluginCapabilityBroker'

vi.mock('electron', () => ({
  app: { getPath: () => '/tmp', getVersion: () => '0.0.0', isPackaged: false, on: vi.fn() },
  ipcMain: { handle: vi.fn(), on: vi.fn(), removeHandler: vi.fn() },
  BrowserWindow: class {},
  WebContentsView: class {},
  session: {},
  shell: {},
  dialog: {},
  net: {},
  protocol: { handle: vi.fn(), registerSchemesAsPrivileged: vi.fn() },
  webContents: { fromId: vi.fn() },
}))

const { FrontendPluginManager } = await import('./frontendPluginManager')

/** writePluginSetting against a stand-in manager: one declared boolean
 *  setting and a storage handler that records what it is asked to write. */
async function write(initiator?: Parameters<InstanceType<typeof FrontendPluginManager>['writePluginSetting']>[3]) {
  const executions: Array<{ initiator?: unknown }> = []
  const fake = {
    pluginSettingsTarget: () => ({
      settings: [{ key: 'autosave', type: 'boolean', title: 'Autosave', default: false }],
      snapshot: { pluginId: 'acme.notes', tier: 'active', packageVersion: '1.0.0' },
    }),
    publicStorageHandler: async (execution: { initiator?: unknown }) => { executions.push(execution); return null },
    running: new Map(),
  }
  const written = await FrontendPluginManager.prototype.writePluginSetting.call(
    fake as never, 'acme.notes', 'autosave', true, ...(initiator ? [initiator] : []) as [],
  )
  return { written, executions }
}

describe('writePluginSetting: who the storage write is attributed to', () => {
  it('is the user for the settings form', async () => {
    const { written, executions } = await write()
    expect(written).toBe(true)
    expect(executions.map((e) => e.initiator)).toEqual([HOST_USER_INITIATOR])
  })

  it('is the agent pane that asked, for plugins_settings_set', async () => {
    const agent = agentInitiatorFor({ paneId: 'p-41', paneName: 'dev', workspace: '/w', callerKind: 'pane' })
    const { written, executions } = await write(agent)
    expect(written).toBe(true)
    expect(executions.map((e) => e.initiator)).toEqual([agent])
  })
})
