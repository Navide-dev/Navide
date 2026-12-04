import { describe, expect, it } from 'vitest'
import { computeDisclosure, disclosureItems, type DisclosureManifestInput } from './pluginDisclosure'

// `backend.channelAdapters` in the install disclosure (0.2.53). The same case
// is pinned in backend/tests/test_plugin_disclosure_channel_adapters.py.

const FIELDS = { fields: [{ key: 'token', label: 'Token', secret: true }] }

function manifest(withAdapters = true): DisclosureManifestInput {
  return {
    schemaVersion: 2, apiVersion: '^1.5.0', id: 'acme.chat', name: 'Acme Chat', version: '1.0.0', publisher: 'acme',
    permissions: { network: { hosts: ['chat.example.com', 'b.example.com'], backend: true } },
    marketplace: { description: 'x', license: 'MIT' },
    backend: {
      entry: 'backend/bin/server', protocolVersion: 1, activation: 'startup',
      methods: ['channel.start', 'channel.stop', 'channel.send'],
      events: ['channel.inbound', 'channel.status'],
      ...(withAdapters ? {
        channelAdapters: [
          { id: 'zed', displayName: 'Zed Chat', hosts: ['chat.example.com', 'b.example.com'], credential: FIELDS },
          { id: 'acme', displayName: 'Acme Chat', hosts: ['chat.example.com'], credential: FIELDS },
        ],
      } : {}),
    },
  } as unknown as DisclosureManifestInput
}

describe('channelAdapters disclosure', () => {
  it('discloses each platform, high risk, in a stable order', () => {
    const d = computeDisclosure(manifest())
    expect(d.channelAdapters).toEqual([
      { id: 'acme', displayName: 'Acme Chat', hosts: ['chat.example.com'] },
      { id: 'zed', displayName: 'Zed Chat', hosts: ['b.example.com', 'chat.example.com'] },
    ])
    expect(d.risk.reasons).toContainEqual({ key: 'channelAdapters', level: 'high' })
    expect(d.summary.clauses).toContainEqual({ key: 'channelAdapters', params: { platforms: ['Acme Chat', 'Zed Chat'], hosts: ['b.example.com', 'chat.example.com'] } })
    expect(disclosureItems(d).filter((i) => i.kind === 'channelAdapter').map((i) => i.key))
      .toEqual(['acme:chat.example.com', 'zed:b.example.com,chat.example.com'])
  })

  it('is absent when not declared', () => {
    const d = computeDisclosure(manifest(false))
    expect(d).not.toHaveProperty('channelAdapters')
    expect(d.risk.reasons.map((r) => r.key)).not.toContain('channelAdapters')
  })
})
