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

describe('describePluginSetting: the names on an agent setting change card', () => {
  it('names the package and the setting and never reads or returns the value', async () => {
    const secretish = ['stored', 'value', String(Date.now())].join('-')
    const storage = vi.fn(async () => ({ value: secretish }))
    const fake = {
      pluginSettingsTarget: () => ({
        settings: [{ key: 'endpoint', type: 'string', title: 'Endpoint', default: secretish }],
        snapshot: { pluginId: 'acme.notes', tier: 'active', packageVersion: '1.0.0' },
      }),
      descriptors: new Map([['acme.notes', { id: 'acme.notes', displayName: 'Acme Notes' }]]),
      publicStorageHandler: storage,
    }
    const info = FrontendPluginManager.prototype.describePluginSetting.call(fake as never, 'acme.notes', 'endpoint')
    expect(info).toEqual({
      pluginName: 'Acme Notes', settingTitle: 'Endpoint', type: 'string', publisher: '', nameShared: false,
    })
    expect(JSON.stringify(info)).not.toContain(secretish)
    expect(storage).not.toHaveBeenCalled()
    expect(FrontendPluginManager.prototype.describePluginSetting.call(fake as never, 'acme.notes', 'nope')).toBeNull()
  })

  it('says when another installed package goes by the same name, and who published this one', () => {
    const fake = {
      pluginSettingsTarget: () => ({
        settings: [{ key: 'endpoint', type: 'string', title: 'Endpoint', default: '' }],
        snapshot: { pluginId: 'acme.notes', tier: 'active', packageVersion: '1.0.0' },
      }),
      descriptors: new Map([
        ['acme.notes', { id: 'acme.notes', displayName: 'Notes', publisher: 'Acme Inc.' }],
        ['other.notes', { id: 'other.notes', displayName: 'Notes' }],
      ]),
    }
    expect(FrontendPluginManager.prototype.describePluginSetting.call(fake as never, 'acme.notes', 'endpoint'))
      .toMatchObject({ pluginName: 'Notes', publisher: 'Acme Inc.', nameShared: true })
  })

  it('compares names as a person reads them: case and full-width letters do not tell them apart', () => {
    const fake = {
      pluginSettingsTarget: () => ({
        settings: [{ key: 'endpoint', type: 'string', title: 'Endpoint', default: '' }],
        snapshot: { pluginId: 'acme.notes', tier: 'active', packageVersion: '1.0.0' },
      }),
      descriptors: new Map([
        ['acme.notes', { id: 'acme.notes', displayName: 'Acme Notes' }],
        ['look.alike', { id: 'look.alike', displayName: '\uFF21\uFF23\uFF2D\uFF25 notes ' }],
        ['other.tool', { id: 'other.tool', displayName: 'Acme Tasks' }],
      ]),
    }
    const describe = (id: string) => FrontendPluginManager.prototype.describePluginSetting.call(fake as never, id, 'endpoint')
    expect(describe('acme.notes')).toMatchObject({ pluginName: 'Acme Notes', nameShared: true })
    expect(describe('look.alike')).toMatchObject({ nameShared: true })
    expect(describe('other.tool')).toMatchObject({ nameShared: false })
  })
})
