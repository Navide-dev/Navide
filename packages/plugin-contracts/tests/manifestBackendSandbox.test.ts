import { describe, expect, it } from 'vitest'
import { parseManifestV2 } from '../src/index'

// G8 (plan 0-2-53_5cd18e, API 1.5.0 / Navide 0.2.53+): `backend.sandbox:
// "none"` asks to run the backend outside the OS sandbox. Any package may
// declare it; the Host grants it only to official navide.* packages. The
// parser, the JSON Schema and the Registry (manifest_v2.py) accept only "none".

function manifest(sandbox?: unknown): Record<string, unknown> {
  return {
    schemaVersion: 2,
    apiVersion: '^1.0.0',
    id: 'acme.webkit',
    name: 'Web Kit',
    version: '1.0.0',
    publisher: 'acme',
    permissions: { system: ['ui', 'web'] },
    marketplace: { description: 'A web fixture.', license: 'MIT' },
    contributes: { views: [{ id: 'main', kind: 'custom', location: 'right', title: 'Web Kit', entry: 'frontend/main/index.html' }] },
    backend: {
      entry: 'backend/acme-webkit', protocolVersion: 1, activation: 'startup', methods: ['pages.open'],
      ...(sandbox === undefined ? {} : { sandbox }),
    },
  }
}

describe('manifest backend.sandbox', () => {
  it('is optional and absent from a parsed manifest that does not declare it', () => {
    expect('sandbox' in parseManifestV2(manifest()).backend!).toBe(false)
  })

  it('keeps "none" as declared', () => {
    expect(parseManifestV2(manifest('none')).backend!.sandbox).toBe('none')
  })

  it('refuses any other value', () => {
    for (const value of ['required', '', null, false, ['none']]) {
      expect(() => parseManifestV2(manifest(value))).toThrow(/backend\.sandbox/)
    }
  })
})
