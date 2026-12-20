import { describe, expect, it } from 'vitest'
import { capabilitiesV1, parseManifestV2 } from '../../../packages/plugin-contracts/src/index'
import { executionPolicyAllows, planPublicCapabilityCall } from './pluginCapabilityBroker'
import { PUBLIC_CAPABILITY_CATALOG } from './pluginCapabilityCatalog'
import { manifestV2CapabilityPolicy } from './pluginPermissions'
import { HOST_DEFAULT_EXECUTION_POLICY } from './executionPolicy'
import { SENSITIVE_CAPABILITIES } from './pluginVerify'
import { computeDisclosure } from '../../shared/pluginDisclosure'

const binding = { pluginId: 'acme.grok', packageVersion: '1.0.0', workspaceId: 'workspace-1', instanceId: 'instance-1', audience: 'main' }
const call = (method: string, args: Record<string, unknown>) =>
  ({ pluginId: binding.pluginId, ns: 'agentConfirm', method, args, reqId: 'req-1' })
const context = (system: string[]) => ({
  publisherEligible: false, userGrant: { packageVersion: binding.packageVersion, system }, runtimeBinding: binding,
}) as never
const agent = { kind: 'agent', source: 'mcp', id: 'agent-1' } as const
const policySnapshot = (mode: 'full' | 'allowlist' | 'denylist', system: string[]) =>
  ({ policy: { schemaVersion: 1, mode, system, shell: [] }, revision: 1, state: 'user' }) as never

describe('agentConfirm in the catalog, the broker and the disclosure', () => {
  it('is two workspace-scoped methods of its own namespace, in both catalogs', () => {
    const json = capabilitiesV1 as { methods: Array<{ address: string; permission: unknown }> }
    for (const address of ['agentConfirm.request', 'agentConfirm.status']) {
      expect(PUBLIC_CAPABILITY_CATALOG[address]).toMatchObject({
        kind: 'method', namespace: 'agentConfirm', scope: 'workspace', eligibility: 'public',
      })
      expect(json.methods.find((method) => method.address === address)).toMatchObject({
        permission: { id: 'system', access: 'agentConfirm', scope: 'workspace' },
      })
    }
  })

  it('describes the optional risk and destination in the catalog', () => {
    const json = capabilitiesV1 as { methods: Array<{ address: string; params: { required: string[]; properties: Record<string, unknown> } }> }
    const params = json.methods.find((method) => method.address === 'agentConfirm.request')!.params
    expect(params.required).toEqual(['summary'])
    expect(params.properties.risk).toEqual({ enum: ['low', 'medium', 'high'] })
    expect(params.properties.destination).toEqual({ type: 'string', minLength: 1, maxLength: 300 })
  })

  it('needs its own declaration and grant, and checks the arguments', () => {
    const declared = manifestV2CapabilityPolicy({ system: ['agentConfirm'] })
    expect(planPublicCapabilityCall(call('request', { summary: 'Delete 3 branches' }), declared, context(['agentConfirm'])))
      .toMatchObject({ kind: 'allow', plan: { address: 'agentConfirm.request', scope: 'workspace' } })
    expect(planPublicCapabilityCall(call('status', { confirmation_id: 'c-1' }), declared, context(['agentConfirm'])))
      .toMatchObject({ kind: 'allow', plan: { address: 'agentConfirm.status', scope: 'workspace' } })
    expect(planPublicCapabilityCall(call('request', { summary: 'x' }), declared, context([])))
      .toMatchObject({ kind: 'deny', response: { error: { code: 'CAPABILITY_DENIED' } } })
    expect(planPublicCapabilityCall(call('request', { summary: 'x' }), manifestV2CapabilityPolicy({ system: ['agents'] }), context(['agentConfirm'])))
      .toMatchObject({ kind: 'deny' })
    expect(planPublicCapabilityCall(call('request', { summary: 'a\nb' }), declared, context(['agentConfirm'])))
      .toMatchObject({ kind: 'deny', response: { error: { code: 'INVALID_ARGUMENT' } } })
    expect(planPublicCapabilityCall(call('request', { summary: 'x', risk: 'medium', destination: '~/Downloads' }), declared, context(['agentConfirm'])))
      .toMatchObject({ kind: 'allow', plan: { address: 'agentConfirm.request' } })
    expect(planPublicCapabilityCall(call('request', { summary: 'x', risk: 'severe' }), declared, context(['agentConfirm'])))
      .toMatchObject({ kind: 'deny', response: { error: { code: 'INVALID_ARGUMENT' } } })
    expect(planPublicCapabilityCall(call('request', { summary: 'x', destination: 'd'.repeat(301) }), declared, context(['agentConfirm'])))
      .toMatchObject({ kind: 'deny', response: { error: { code: 'INVALID_ARGUMENT' } } })
  })

  it('is in the Host default agent policy: asking the user changes nothing by itself', () => {
    expect(HOST_DEFAULT_EXECUTION_POLICY.system).toContain('agentConfirm')
    expect(executionPolicyAllows(agent, policySnapshot('allowlist', ['agents']), 'agentConfirm')).toBe(false)
    expect(executionPolicyAllows(agent, policySnapshot('allowlist', ['agentConfirm']), 'agentConfirm')).toBe(true)
  })

  it('is disclosed as low risk and not marked sensitive', () => {
    expect(SENSITIVE_CAPABILITIES).not.toContain('agentConfirm')
    const disclosure = computeDisclosure({
      schemaVersion: 2, id: 'acme.grok', version: '1.0.0', publisher: 'acme', permissions: { system: ['agentConfirm'] },
    } as never)
    expect(disclosure.risk.level).toBe('low')
    expect(disclosure.risk.reasons).toEqual([{ key: 'system.agentConfirm', level: 'low' }])
    expect(disclosure.summary.clauses).toContainEqual({ key: 'agentConfirm', params: {} })
    expect(parseManifestV2({
      schemaVersion: 2, apiVersion: '^1.0.0', id: 'acme.grok', name: 'Grok', version: '1.0.0', publisher: 'acme',
      permissions: { system: ['agentConfirm'] }, marketplace: { description: 'Grok', license: 'MIT' },
      contributes: { views: [{ id: 'main', kind: 'custom', location: 'window', title: 'Grok', entry: 'index.html' }] },
    }).permissions.system).toEqual(['agentConfirm'])
  })
})
