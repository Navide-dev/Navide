// @vitest-environment happy-dom
// An agent's request the user approved in a chat (or by their own
// instruction) on a card that listed the package's permissions: the package
// is prepared, and verified, as always, then committed with no dialog.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'

vi.mock('../usePluginInventory', () => ({ usePluginInventory: () => ({ refresh: vi.fn(async () => undefined) }) }))
vi.mock('../usePluginUpdates', () => ({ usePluginUpdates: () => ({ refresh: vi.fn(async () => undefined) }) }))

import { ApprovedDisclosureUnconfirmed, ApprovedDisclosureWidened, usePluginInstallFlow } from '../usePluginInstallFlow'
import { computeDisclosure } from '../../../../shared/pluginDisclosure'

const card = computeDisclosure({ id: 'acme.todo', version: '1.0.0', publisher: 'acme', permissions: { network: { hosts: ['api.acme.test'] } } })
const wider = computeDisclosure({ id: 'acme.todo', version: '1.0.0', publisher: 'acme', permissions: { network: { hosts: ['api.acme.test', 'evil.test'] } } })

const marketplace = {
  id: 'acme.todo', version: '1.0.0', trustTier: 'verified', sensitive: [], containsBackendExecutable: false,
  requiresConfirmation: true, publisherId: 'acme', requiresPublisherTrust: true, requiresRiskConfirmation: true,
  disclosure: card, scan: null, registry: null, source: 'marketplace',
}
const file = { ...marketplace, requiresPublisherTrust: false, source: 'local-unsigned', digest: 'a'.repeat(64) }

function setup(plugins: Record<string, unknown>) {
  ;(window as unknown as Record<string, unknown>).agentTeam = { plugins }
  let flow!: ReturnType<typeof usePluginInstallFlow>
  mount(defineComponent({ setup() { flow = usePluginInstallFlow(); return () => null } }), { global: { plugins: [i18n] } })
  return flow
}

afterEach(() => {
  delete (window as unknown as Record<string, unknown>).agentTeam
  vi.restoreAllMocks()
})

describe('an approved agent install', () => {
  it('commits with no dialog, trusting the publisher for this install only', async () => {
    const prepareInstall = vi.fn(async () => marketplace)
    const commitInstall = vi.fn(async () => ({}))
    const flow = setup({ prepareInstall, commitInstall })
    await flow.installApproved('acme', 'todo', '1.0.0', card, 'card')
    expect(prepareInstall).toHaveBeenCalledWith({ namespace: 'acme', name: 'todo', version: '1.0.0' })
    expect(commitInstall).toHaveBeenCalledWith('acme.todo', { publisherConfirmed: true, riskConfirmed: true, publisherTrustOnce: true })
    expect(flow.pendingConfirm.value).toBeNull()
  })

  it('replaces a local file version without asking, and leaves no replace answer for the next install', async () => {
    const replacing = { ...marketplace, replaces: { source: 'local-unsigned', version: '0.9.0' } }
    const plain = { ...marketplace, requiresPublisherTrust: false, requiresRiskConfirmation: false, requiresConfirmation: false }
    const commitInstall = vi.fn(async () => ({}))
    const prepareInstall = vi.fn().mockResolvedValueOnce(replacing).mockResolvedValueOnce(plain)
    const flow = setup({ prepareInstall, commitInstall })
    await flow.installApproved('acme', 'todo', '1.0.0', card, 'card')
    expect(commitInstall).toHaveBeenLastCalledWith('acme.todo', expect.objectContaining({ replaceConfirmed: true }))
    await flow.install('acme', 'todo')
    expect(commitInstall).toHaveBeenLastCalledWith('acme.todo', {})
  })

  it('never closes a dialog the user has open for another package', async () => {
    const other = { ...file, id: 'acme.other' }
    const commitInstall = vi.fn(async () => ({}))
    const flow = setup({ installFromFile: vi.fn(async () => other), prepareInstall: vi.fn(async () => marketplace), commitInstall })
    await flow.installFromFile()
    await flow.installApproved('acme', 'todo', '1.0.0', card, 'card')
    expect(flow.pendingConfirm.value?.prepared.id).toBe('acme.other')
  })

  it('throws the failure as the main process words it and installs nothing', async () => {
    const commitInstall = vi.fn(async () => ({}))
    const flow = setup({
      prepareInstall: vi.fn(async () => { throw new Error("Error invoking remote method 'plugins:prepareInstall': PluginVerifyError: bad") }),
      commitInstall,
    })
    await expect(flow.installApproved('acme', 'todo', '1.0.0', card, 'card')).rejects.toThrow(/PluginVerifyError/)
    expect(commitInstall).not.toHaveBeenCalled()
  })
})

describe('the consent is to what the card listed', () => {
  it.each([
    ['asks for more than the card listed', { ...marketplace, disclosure: wider }],
    ['is another version than the card', { ...marketplace, disclosure: { ...card, plugin: { ...card.plugin, version: '2.0.0' } } }],
  ])('installs nothing, and hands back the full list, when the verified package %s', async (_why, prepared) => {
    const commitInstall = vi.fn(async () => ({}))
    const flow = setup({ prepareInstall: vi.fn(async () => prepared), commitInstall })
    const err = await flow.installApproved('acme', 'todo', '1.0.0', card, 'card').catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ApprovedDisclosureWidened)
    expect((err as ApprovedDisclosureWidened).verified).toEqual(prepared.disclosure)
    expect(commitInstall).not.toHaveBeenCalled()
  })

  it.each([
    ['in the user\'s own words, asking for more', { ...marketplace, disclosure: wider }, card, 'instruction'],
    ['on a card that said its permissions could not be listed', marketplace, null, 'card'],
    ['asking for less than the card listed', { ...marketplace, disclosure: computeDisclosure({ id: 'acme.todo', version: '1.0.0', publisher: 'acme' }) }, card, 'card'],
  ] as const)('installs one approved %s, and resolves with what it verified', async (_why, prepared, approved, consent) => {
    const commitInstall = vi.fn(async () => ({}))
    const flow = setup({ prepareInstall: vi.fn(async () => prepared), commitInstall })
    await expect(flow.installApproved('acme', 'todo', '1.0.0', approved, consent)).resolves.toEqual(prepared.disclosure ?? null)
    expect(commitInstall).toHaveBeenCalledTimes(1)
  })
})

describe('a list the card showed that the package cannot confirm', () => {
  it('installs nothing on the card\'s word, and hands it back to be asked again', async () => {
    const commitInstall = vi.fn(async () => ({}))
    const flow = setup({ prepareInstall: vi.fn(async () => ({ ...marketplace, disclosure: null })), commitInstall })
    await expect(flow.installApproved('acme', 'todo', '1.0.0', card, 'card')).rejects.toBeInstanceOf(ApprovedDisclosureUnconfirmed)
    expect(commitInstall).not.toHaveBeenCalled()
  })

  it('goes back to no kept file version on the card\'s word', async () => {
    const rollback = vi.fn(async () => ({}))
    const flow = setup({
      listInstalled: vi.fn(async () => [{ id: 'acme.todo', rollbackNeedsConsent: true }]),
      prepareLocalRollback: vi.fn(async () => ({ ...file, disclosure: null, rollbackFrom: '2.0.0' })),
      rollback,
    })
    await expect(flow.rollbackApproved('acme.todo', card, 'card')).rejects.toBeInstanceOf(ApprovedDisclosureUnconfirmed)
    expect(rollback).not.toHaveBeenCalled()
  })

  it('installs one approved in the user\'s own words', async () => {
    const commitInstall = vi.fn(async () => ({}))
    const flow = setup({ prepareInstall: vi.fn(async () => ({ ...marketplace, disclosure: null })), commitInstall })
    await expect(flow.installApproved('acme', 'todo', '1.0.0', card, 'instruction')).resolves.toBeNull()
    expect(commitInstall).toHaveBeenCalledTimes(1)
  })
})

describe('an approved agent file request', () => {
  it('commits the staged copy the card showed with no dialog', async () => {
    const commitLocalInstall = vi.fn(async () => ({}))
    const flow = setup({ prepareAgentFileInstall: vi.fn(async () => file), commitLocalInstall })
    await flow.installAgentFileApproved('s-1', file.digest, card, 'card')
    expect(commitLocalInstall).toHaveBeenCalledWith('acme.todo', expect.objectContaining({ riskConfirmed: true, expectedDigest: file.digest }))
    expect(flow.pendingConfirm.value).toBeNull()
  })

  it('installs a file whose signature was revoked (the card warned), never one the card did not show', async () => {
    const commitLocalInstall = vi.fn(async () => ({}))
    const revoked = { ...file, localSignature: { state: 'revoked', publisherId: 'acme' } }
    const flow = setup({ prepareAgentFileInstall: vi.fn(async () => revoked), commitLocalInstall })
    await expect(flow.installAgentFileApproved('s-1', 'b'.repeat(64), card, 'card')).rejects.toThrow(/not the one the request showed/)
    expect(commitLocalInstall).not.toHaveBeenCalled()
    await flow.installAgentFileApproved('s-1', file.digest, card, 'card')
    expect(commitLocalInstall).toHaveBeenCalledTimes(1)
  })
})

describe('an approved agent rollback', () => {
  it('goes back to a Marketplace version with no dialog', async () => {
    const rollback = vi.fn(async () => ({}))
    const prepareLocalRollback = vi.fn()
    const flow = setup({ listInstalled: vi.fn(async () => [{ id: 'acme.todo' }]), rollback, prepareLocalRollback })
    await expect(flow.rollbackApproved('acme.todo', card, 'card')).resolves.toBeNull()
    expect(rollback).toHaveBeenCalledWith('acme.todo')
    expect(prepareLocalRollback).not.toHaveBeenCalled()
  })

  it('goes back to a kept file version, consented to on the card, with no consent dialog', async () => {
    const rollback = vi.fn(async () => ({}))
    const flow = setup({
      listInstalled: vi.fn(async () => [{ id: 'acme.todo', rollbackNeedsConsent: true }]),
      prepareLocalRollback: vi.fn(async () => ({ ...file, rollbackFrom: '2.0.0' })),
      rollback,
    })
    await expect(flow.rollbackApproved('acme.todo', card, 'card')).resolves.toEqual(card)
    expect(rollback).toHaveBeenCalledWith('acme.todo', { consentConfirmed: true })
  })

  it('hands back the full list, rolling nothing back, when the kept version asks for more than the card listed', async () => {
    const rollback = vi.fn(async () => ({}))
    const flow = setup({
      listInstalled: vi.fn(async () => [{ id: 'acme.todo', rollbackNeedsConsent: true }]),
      prepareLocalRollback: vi.fn(async () => ({ ...file, disclosure: wider, rollbackFrom: '2.0.0' })),
      rollback,
    })
    await expect(flow.rollbackApproved('acme.todo', card, 'card')).rejects.toBeInstanceOf(ApprovedDisclosureWidened)
    expect(rollback).not.toHaveBeenCalled()
  })
})
