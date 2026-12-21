import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it, vi } from 'vitest'

vi.mock('electron', () => ({
  app: { isPackaged: false, getVersion: () => '0.2.59' },
  BrowserWindow: { fromWebContents: vi.fn() },
  ipcMain: { handle: vi.fn() },
}))
import { AiCliOpenedPanes } from './aiCliOpenAgents'
import { FrontendPluginManager } from './frontendPluginManager'
import type { HostConsentAnswer, HostConsentRequest } from './hostConsentCard'
import { PlansBridgeError, type PlansBridgeContext } from './plansBridge'

const WS = '/work/project'
const PLUGIN = 'acme.rehearsal'

/** The manager with its backend, consent card and grant check stubbed: the
 *  package backend's `group-chat` port as a bridge call reaches it. */
function setup(answer: HostConsentAnswer) {
  const manager = new FrontendPluginManager()
  const sent: Array<{ type: string; payload: Record<string, unknown> }> = []
  const client = {
    send: vi.fn(async (type: string, payload: Record<string, unknown>) => {
      sent.push({ type, payload })
      if (type === 'agents.public') {
        return { ok: true, error: null, payload: { panes: [
          { paneId: 'p-own', name: 'critic', agentKey: 'claude' },
          { paneId: 'p-user', name: 'lead', agentKey: 'codex' },
        ] } }
      }
      return { ok: true, error: null, payload: { chatId: 'c-1' } }
    }),
  }
  const ask = vi.fn(async (_request: HostConsentRequest) => answer)
  const store = new AiCliOpenedPanes(mkdtempSync(join(tmpdir(), 'group-chat-consent-')))
  store.add(PLUGIN, WS, 'p-own')
  manager.setAiCliOpenedPanes(store, () => undefined)
  const internals = manager as unknown as Record<string, unknown>
  internals.ensureBackend = () => client
  internals.thirdPartyAgentsGrantAllows = () => true
  manager.askConsentCard = ask
  const context = {
    signal: new AbortController().signal,
    authorizedPlanRoot: WS,
    runtime: { pluginId: PLUGIN },
  } as unknown as PlansBridgeContext
  const run = (args: Record<string, unknown>) => manager.createThirdPartyGroupChatPort().run('create', args, context)
  const created = () => sent.filter((entry) => entry.type === 'groupChat.public' && entry.payload.operation === 'create')
  return { run, ask, created }
}

describe('a package backend putting panes in its group chat', () => {
  it('asks before adding a pane it did not open, and declined changes nothing', async () => {
    const { run, ask, created } = setup(false)
    const error = await run({ name: 'drill', members: ['p-own', 'p-user'] }).catch((caught: unknown) => caught)
    expect(error).toBeInstanceOf(PlansBridgeError)
    expect((error as PlansBridgeError).code).toBe('USER_CANCELLED')
    expect(ask).toHaveBeenCalledTimes(1)
    expect(ask.mock.calls[0][0]).toMatchObject({
      kind: 'plugin.group_members',
      items: [{ id: 'p-user', label: 'lead', lines: ['Codex', 'Group chat: drill'] }],
    })
    expect(created()).toEqual([])
  })

  it('goes ahead once the user allows it', async () => {
    const { run, ask, created } = setup(true)
    await expect(run({ name: 'drill', members: ['p-user'] })).resolves.toEqual({ chatId: 'c-1' })
    expect(ask).toHaveBeenCalledTimes(1)
    expect(created()).toHaveLength(1)
  })

  it('needs no card for the panes it opened itself', async () => {
    const { run, ask, created } = setup(false)
    await expect(run({ name: 'drill', members: ['p-own'] })).resolves.toEqual({ chatId: 'c-1' })
    expect(ask).not.toHaveBeenCalled()
    expect(created()).toHaveLength(1)
  })
})
