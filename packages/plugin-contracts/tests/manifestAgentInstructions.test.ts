import { describe, expect, it } from 'vitest'
import { AGENT_INSTRUCTIONS_MAX_LENGTH, isValidAgentInstructions, parseManifestV2 } from '../src/index'

// 0.2.53 (plan 0-2-53_5cd18e P2): `agentInstructions` is appended to the Navide
// MCP server instructions under a label naming the plugin. The parser, the JSON
// Schema and the Registry (manifest_v2.py) agree on the rule.

function manifest(extra: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    schemaVersion: 2,
    apiVersion: '^1.0.0',
    id: 'acme.notes',
    name: 'Notes',
    version: '1.0.0',
    publisher: 'acme',
    permissions: { system: ['ui'] },
    marketplace: { description: 'A notes fixture.', license: 'MIT' },
    contributes: { views: [{ id: 'main', kind: 'custom', location: 'right', title: 'Notes', entry: 'frontend/main/index.html' }] },
    ...extra,
  }
}

describe('manifest agentInstructions', () => {
  it('is optional and absent from a parsed manifest that does not declare it', () => {
    expect('agentInstructions' in parseManifestV2(manifest())).toBe(false)
  })

  it('keeps multi-line plain text as declared', () => {
    const text = 'Use notes_add to keep a note.\n\tOne note per call.'
    expect(parseManifestV2(manifest({ agentInstructions: text })).agentInstructions).toBe(text)
  })

  it('accepts the longest text and refuses one code unit more', () => {
    expect(isValidAgentInstructions('x'.repeat(AGENT_INSTRUCTIONS_MAX_LENGTH))).toBe(true)
    expect(() => parseManifestV2(manifest({ agentInstructions: 'x'.repeat(AGENT_INSTRUCTIONS_MAX_LENGTH + 1) }))).toThrow(/agentInstructions/)
  })

  it.each([
    ['empty', ''],
    ['blank', '  \n '],
    ['a control character', 'a\u0007b'],
    ['a carriage return', 'a\rb'],
    ['a zero-width character', 'a​b'],
    ['a line separator', 'a b'],
    ['a tag character', 'a\u{e0041}b'],
    ['not a string', 42],
  ])('refuses %s', (_label, value) => {
    expect(() => parseManifestV2(manifest({ agentInstructions: value }))).toThrow(/agentInstructions/)
  })

  it('is refused on an extension pack', () => {
    const pack = { ...manifest({ agentInstructions: 'hi', extensionPack: ['acme.one'] }) }
    delete pack.contributes
    pack.permissions = {}
    expect(() => parseManifestV2(pack)).toThrow(/extension pack/)
  })
})
