import { createHash } from 'node:crypto'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { verifiedRegistryArtifact, type OfficialArtifactContext } from '../../scripts/official-registry-artifact.mjs'

// The build stages each pinned first-party plugin from the official Registry
// (scripts/stage-official-plugin-artifacts.mjs). A fake Registry counts what
// one build asks it for.
const ID = 'navide.git'
const VERSION = '1.0.0'
const TARGET = 'universal'
const packageBytes = new Uint8Array(Buffer.from('the signed package'))
const lockedDigest = createHash('sha256').update(packageBytes).digest('hex')

class MissingError extends Error {}

let cacheRoot = ''
let requests: string[] = []
let freshDetail: { fresh: boolean }

function context(overrides: Partial<OfficialArtifactContext> = {}): OfficialArtifactContext {
  return {
    host: {
      OFFICIAL_PLUGIN_VERSIONS: { [ID]: VERSION },
      OfficialArtifactMissingError: MissingError,
      selectOfficialVersion: () => undefined,
      // Trust metadata that expired no longer verifies.
      verifyOfficialArtifact: ({ detail }) => {
        if (!(detail as { fresh?: boolean }).fresh) throw new Error('registry trust metadata expired')
        return { digest: lockedDigest, files: [] }
      },
      currentPluginHostTarget: () => 'darwin-arm64',
    },
    lock: { registry: 'https://registry.test', plugins: { [ID]: { version: VERSION, artifacts: { [TARGET]: lockedDigest } } } },
    cacheRoot,
    allowOfflineCache: false,
    rootKeyPem: 'root',
    fetch: async (url) => {
      requests.push(url)
      if (url.endsWith('/download')) {
        return { ok: true, status: 200, arrayBuffer: async () => packageBytes.slice().buffer } as Response
      }
      return { ok: true, status: 200, json: async () => freshDetail } as Response
    },
    ...overrides,
  }
}

function cache(detail: unknown, bytes: Uint8Array = packageBytes): string {
  const directory = join(cacheRoot, ID, VERSION, TARGET)
  mkdirSync(directory, { recursive: true })
  writeFileSync(join(directory, 'detail.json'), `${JSON.stringify(detail)}\n`)
  writeFileSync(join(directory, 'package.vsix'), bytes)
  return directory
}

beforeEach(() => {
  cacheRoot = mkdtempSync(join(tmpdir(), 'navide-official-cache-'))
  requests = []
  freshDetail = { fresh: true }
})

afterEach(() => {
  rmSync(cacheRoot, { recursive: true, force: true })
})

describe('staging a pinned official plugin', () => {
  it('builds from a cached copy that matches the lock and verifies, without asking the Registry', async () => {
    cache({ fresh: true })
    const artifact = await verifiedRegistryArtifact(context(), { id: ID, target: TARGET })
    expect(requests).toEqual([])
    expect(artifact).toMatchObject({ version: VERSION, digest: lockedDigest })
    expect(Buffer.from(artifact.bytes)).toEqual(Buffer.from(packageBytes))
  })

  it('asks the Registry when there is no cached copy, and keeps the verified download', async () => {
    await verifiedRegistryArtifact(context(), { id: ID, target: TARGET })
    expect(requests).toEqual([
      'https://registry.test/api/extensions/navide/git',
      'https://registry.test/api/extensions/navide/git/1.0.0/download',
    ])
    const directory = join(cacheRoot, ID, VERSION, TARGET)
    expect(readFileSync(join(directory, 'package.vsix'))).toEqual(Buffer.from(packageBytes))
  })

  it('asks the Registry when the cached copy no longer verifies, and replaces it', async () => {
    const directory = cache({ fresh: false })
    await verifiedRegistryArtifact(context(), { id: ID, target: TARGET })
    expect(requests).toHaveLength(2)
    expect(JSON.parse(readFileSync(join(directory, 'detail.json'), 'utf8'))).toEqual({ fresh: true })
  })

  it('asks the Registry when the cached copy is not the one the lock pins', async () => {
    cache({ fresh: true }, new Uint8Array(Buffer.from('another package')))
    await verifiedRegistryArtifact(context(), { id: ID, target: TARGET })
    expect(requests).toHaveLength(2)
  })

  it('always asks the Registry when told to check it (release.sh --check-registry)', async () => {
    cache({ fresh: true })
    await verifiedRegistryArtifact(context({ forceRegistry: true }), { id: ID, target: TARGET })
    expect(requests).toHaveLength(2)
    // A version the Registry no longer lists fails, whatever the cache holds.
    requests = []
    const missing = context({
      forceRegistry: true,
      fetch: async (url) => {
        requests.push(url)
        return { ok: false, status: 404 } as Response
      },
    })
    await expect(verifiedRegistryArtifact(missing, { id: ID, target: TARGET })).rejects.toThrow('the Registry is unreachable')
    expect(requests).toHaveLength(1)
  })
})
