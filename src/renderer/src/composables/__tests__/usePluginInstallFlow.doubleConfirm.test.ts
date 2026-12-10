// @vitest-environment happy-dom
// A second click on an approval while the first is still committing sent
// commitLocalInstall again ("no prepared local install"), and the error it
// left behind made an install that had succeeded read as failed.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'

vi.mock('../usePluginInventory', () => ({ usePluginInventory: () => ({ refresh: vi.fn(async () => undefined) }) }))
vi.mock('../usePluginUpdates', () => ({ usePluginUpdates: () => ({ refresh: vi.fn(async () => undefined) }) }))

import { usePluginInstallFlow } from '../usePluginInstallFlow'

const prepared = {
  id: 'acme.todo', version: '1.0.0', trustTier: 'unsigned', sensitive: [], containsBackendExecutable: false,
  requiresConfirmation: true, publisherId: 'acme', requiresPublisherTrust: false, requiresRiskConfirmation: true,
  disclosure: null, scan: null, registry: null, source: 'local-unsigned', digest: 'a'.repeat(64),
}

function setup(plugins: Record<string, unknown>) {
  ;(window as unknown as Record<string, unknown>).agentTeam = { plugins }
  let flow!: ReturnType<typeof usePluginInstallFlow>
  mount(defineComponent({ setup() { flow = usePluginInstallFlow(); return () => null } }), { global: { plugins: [i18n] } })
  return flow
}

/** A commit that stays in flight until released. */
function slowCommit() {
  let release!: () => void
  const gate = new Promise<void>((resolve) => { release = resolve })
  const commit = vi.fn(async () => { await gate; return {} })
  return { commit, release: () => release() }
}

afterEach(() => {
  delete (window as unknown as Record<string, unknown>).agentTeam
  vi.restoreAllMocks()
})

describe('an approval clicked again while the first is still committing', () => {
  it('confirmRisk commits once', async () => {
    const { commit, release } = slowCommit()
    const flow = setup({ installFromFile: vi.fn(async () => prepared), commitLocalInstall: commit })
    await flow.installFromFile()
    const first = flow.confirmRisk()
    const second = flow.confirmRisk()
    release()
    await Promise.all([first, second])
    expect(commit).toHaveBeenCalledTimes(1)
    expect(flow.error.value).toBe('')
  })

  it('confirmPublisher commits once', async () => {
    const { commit, release } = slowCommit()
    const marketplace = { ...prepared, source: 'marketplace', requiresPublisherTrust: true, requiresRiskConfirmation: false, requiresConfirmation: false }
    const flow = setup({ prepareInstall: vi.fn(async () => marketplace), commitInstall: commit })
    await flow.install('acme', 'todo')
    expect(flow.pendingStep.value).toBe('publisher')
    const first = flow.confirmPublisher()
    const second = flow.confirmPublisher()
    release()
    await Promise.all([first, second])
    expect(commit).toHaveBeenCalledTimes(1)
  })

  it('confirmReplace commits once', async () => {
    const { commit, release } = slowCommit()
    const replacing = { ...prepared, source: 'marketplace', requiresRiskConfirmation: false, requiresConfirmation: false, replaces: { source: 'local-unsigned', version: '0.9.0' } }
    const flow = setup({ prepareInstall: vi.fn(async () => replacing), commitInstall: commit })
    await flow.install('acme', 'todo')
    expect(flow.pendingStep.value).toBe('replace')
    const first = flow.confirmReplace()
    const second = flow.confirmReplace()
    release()
    await Promise.all([first, second])
    expect(commit).toHaveBeenCalledTimes(1)
  })
})

describe('an approval that succeeds after a failed one', () => {
  it('leaves no error behind', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    let attempts = 0
    const flow = setup({
      installFromFile: vi.fn(async () => prepared),
      commitLocalInstall: vi.fn(async () => {
        attempts += 1
        if (attempts === 1) throw new Error("Error invoking remote method 'plugins:commitLocalInstall': Error: plugin transaction already in progress for acme.todo")
        return {}
      }),
      preparedLocalInstall: vi.fn(async () => ({ present: true })),
    })
    await flow.installFromFile()
    await flow.confirmRisk()
    expect(flow.error.value).not.toBe('')
    await flow.confirmRisk()
    expect(flow.pendingConfirm.value).toBeNull()
    expect(flow.error.value).toBe('')
  })
})
