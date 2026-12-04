import { describe, expect, it } from 'vitest'
import { parseManifestV2 } from '../src/index'

// 0.2.53 (API 1.5.0): `backend.channelAdapters`, chat platforms a native
// backend speaks for Navide's chat channels. The parser and the Registry
// (manifest_v2.py) apply the same rules; the JSON Schema states the shapes.

function manifest(over: { adapter?: Record<string, unknown>; methods?: string[]; events?: string[]; network?: Record<string, unknown> } = {}): Record<string, any> {
  return {
    schemaVersion: 2,
    apiVersion: '^1.5.0',
    id: 'acme.chat',
    name: 'Acme Chat',
    version: '1.0.0',
    publisher: 'acme',
    permissions: { network: over.network ?? { hosts: ['chat.example.com', 'files.example.com'], backend: true } },
    marketplace: { description: 'A chat platform fixture.', license: 'MIT' },
    backend: {
      entry: 'backend/bin/server',
      protocolVersion: 1,
      activation: 'startup',
      methods: over.methods ?? ['channel.start', 'channel.stop', 'channel.send', 'channel.edit'],
      events: over.events ?? ['channel.inbound', 'channel.status'],
      channelAdapters: [{
        id: 'acme',
        displayName: 'Acme Chat',
        hosts: ['chat.example.com'],
        credential: { fields: [{ key: 'token', label: 'Bot token', secret: true }, { key: 'server', label: 'Server' }] },
        ...over.adapter,
      }],
    },
  }
}

function refusal(raw: unknown): string {
  try {
    parseManifestV2(raw)
  } catch (error) {
    return error instanceof Error ? error.message : String(error)
  }
  throw new Error('expected the manifest to be refused')
}

describe('backend.channelAdapters', () => {
  it('keeps a valid declaration as written', () => {
    const parsed = parseManifestV2(manifest({ adapter: { textLimit: 2000, capabilities: { edit: true } } }))
    expect(parsed.backend?.channelAdapters).toEqual([{
      id: 'acme',
      displayName: 'Acme Chat',
      hosts: ['chat.example.com'],
      textLimit: 2000,
      capabilities: { edit: true },
      credential: { fields: [{ key: 'token', label: 'Bot token', secret: true }, { key: 'server', label: 'Server' }] },
    }])
    const raw = manifest()
    delete raw.backend.channelAdapters
    expect(parseManifestV2(raw).backend).not.toHaveProperty('channelAdapters')
  })

  it('needs the backend network port and the channel methods and events', () => {
    expect(refusal(manifest({ network: { hosts: ['chat.example.com'] } }))).toContain('permissions.network.backend')
    expect(refusal(manifest({ methods: ['channel.start', 'channel.stop'] }))).toContain('"channel.send" in backend.methods')
    expect(refusal(manifest({ events: ['channel.inbound'] }))).toContain('"channel.status" in backend.events')
    expect(refusal(manifest({ adapter: { capabilities: { typing: true } } }))).toContain('"channel.typing" in backend.methods')
  })

  it('sends a credential only to declared hosts, never a wildcard', () => {
    expect(refusal(manifest({ adapter: { hosts: ['other.example.com'] } }))).toContain('permissions.network.hosts')
    expect(refusal(manifest({
      network: { hosts: ['*.example.com'], backend: true },
      adapter: { hosts: ['*.example.com'] },
    }))).toContain('no wildcard')
  })

  it('refuses malformed adapters and credential fields', () => {
    expect(refusal(manifest({ adapter: { id: 'Acme' } }))).toContain('.id must match')
    expect(refusal(manifest({ adapter: { displayName: 'Acme <b>' } }))).toContain('plain text')
    expect(refusal(manifest({ adapter: { textLimit: 10 } }))).toContain('textLimit')
    expect(refusal(manifest({ adapter: { extra: 1 } }))).toContain('unknown key')
    expect(refusal(manifest({ adapter: { credential: { fields: [] } } }))).toContain('credential.fields')
    expect(refusal(manifest({ adapter: { credential: { fields: [{ key: 'account', label: 'Account' }] } } }))).toContain('.key must match')
    expect(refusal(manifest({ adapter: { credential: { fields: [{ key: 'a', label: 'A' }, { key: 'a', label: 'B' }] } } }))).toContain('repeated')
  })
})
