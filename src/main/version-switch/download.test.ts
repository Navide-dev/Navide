import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createHash } from 'node:crypto'
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import {
  catalogGithubUrl,
  catalogSiteUrl,
  RELEASE_CATALOG_GITHUB_URL,
  RELEASE_CATALOG_URL,
  type CatalogAsset,
} from '../../shared/releaseCatalog'
import { downloadVerifiedInstaller, type FetchStream } from './download'
import { loadReleaseCatalog, type FetchText } from './catalog-source'

let root: string

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'version-switch-download-'))
})

afterEach(() => {
  rmSync(root, { recursive: true, force: true })
})

const VERSION = '0.2.50'
const FILE = 'Navide-0.2.50-arm64.zip'
const PAYLOAD = Buffer.from('installer-bytes-'.repeat(4096))

function sha512(bytes: Buffer): string {
  return createHash('sha512').update(bytes).digest('base64')
}

function asset(overrides: Partial<CatalogAsset> = {}): CatalogAsset {
  return {
    fileName: FILE,
    url: catalogSiteUrl(VERSION, FILE),
    githubUrl: catalogGithubUrl(VERSION, FILE),
    sha512: sha512(PAYLOAD),
    size: PAYLOAD.length,
    install: 'auto',
    ...overrides,
  }
}

type Reply = Buffer | number | Error

/** A fake network: each URL answers with bytes, an HTTP status or a thrown error. */
function network(replies: Record<string, Reply>): FetchStream & { calls: string[] } {
  const calls: string[] = []
  const fetchStream = (async (url: string) => {
    calls.push(url)
    const reply = replies[url] ?? 404
    if (reply instanceof Error) throw reply
    if (typeof reply === 'number') return { status: reply, contentLength: null, body: (async function* () {})() }
    return {
      status: 200,
      contentLength: reply.length,
      body: (async function* () {
        for (let i = 0; i < reply.length; i += 8192) yield reply.subarray(i, i + 8192)
      })(),
    }
  }) as unknown as FetchStream & { calls: string[] }
  fetchStream.calls = calls
  return fetchStream
}

const PLENTY = (): number => 1024 ** 4

describe('downloadVerifiedInstaller', () => {
  it('stops reading as soon as a source sends more than the catalog size', async () => {
    let chunksRead = 0
    const endless = (async () => ({
      status: 200,
      contentLength: null,
      body: (async function* () {
        for (;;) {
          chunksRead++
          if (chunksRead > 10_000) throw new Error('kept reading')
          yield PAYLOAD.subarray(0, 8192)
        }
      })(),
    })) as unknown as FetchStream
    const result = await downloadVerifiedInstaller({ version: VERSION, asset: asset(), destDir: root, fetchStream: endless, freeBytes: PLENTY })
    expect(result).toMatchObject({ ok: false, failure: 'checksum-mismatch' })
    // Both sources are tried; each stops one chunk past the size.
    expect(chunksRead).toBeLessThanOrEqual(2 * (Math.ceil(PAYLOAD.length / 8192) + 1))
    expect(readdirSync(root)).toEqual([])
  })

  it('downloads from the download site, checks sha512 and reports progress', async () => {
    const net = network({ [catalogSiteUrl(VERSION, FILE)]: PAYLOAD })
    const progress: number[] = []
    const result = await downloadVerifiedInstaller({
      version: VERSION,
      asset: asset(),
      destDir: root,
      fetchStream: net,
      freeBytes: PLENTY,
      onProgress: (p) => progress.push(p.transferredBytes),
    })
    expect(result).toEqual({ ok: true, path: join(root, FILE), source: 'site' })
    expect(readFileSync(join(root, FILE)).equals(PAYLOAD)).toBe(true)
    expect(net.calls).toEqual([catalogSiteUrl(VERSION, FILE)])
    expect(progress.at(-1)).toBe(PAYLOAD.length)
    expect([...progress].sort((a, b) => a - b)).toEqual(progress)
  })

  it.each([
    ['404 (old version not mirrored yet)', 404],
    ['403', 403],
    ['a network error', Object.assign(new Error('getaddrinfo ENOTFOUND dl.navide.dev'), { code: 'ENOTFOUND' })],
  ])('falls back to GitHub when the download site answers %s', async (_label, siteReply) => {
    const net = network({
      [catalogSiteUrl(VERSION, FILE)]: siteReply as Reply,
      [catalogGithubUrl(VERSION, FILE)]: PAYLOAD,
    })
    const result = await downloadVerifiedInstaller({
      version: VERSION,
      asset: asset(),
      destDir: root,
      fetchStream: net,
      freeBytes: PLENTY,
    })
    expect(result).toEqual({ ok: true, path: join(root, FILE), source: 'github' })
    expect(net.calls).toEqual([catalogSiteUrl(VERSION, FILE), catalogGithubUrl(VERSION, FILE)])
  })

  it('fails as a download failure only when both sources fail, leaving nothing behind', async () => {
    const net = network({ [catalogSiteUrl(VERSION, FILE)]: 403, [catalogGithubUrl(VERSION, FILE)]: new Error('ETIMEDOUT') })
    const result = await downloadVerifiedInstaller({
      version: VERSION,
      asset: asset(),
      destDir: root,
      fetchStream: net,
      freeBytes: PLENTY,
    })
    expect(result).toMatchObject({ ok: false, failure: 'download-failed' })
    expect(readdirSync(root)).toEqual([])
  })

  it('uses only the official URLs, whatever the catalog entry says', async () => {
    const net = network({ [catalogSiteUrl(VERSION, FILE)]: PAYLOAD })
    await downloadVerifiedInstaller({
      version: VERSION,
      asset: asset({ url: 'https://evil.example/Navide-0.2.50-arm64.zip' }),
      destDir: root,
      fetchStream: net,
      freeBytes: PLENTY,
    })
    expect(net.calls).toEqual([catalogSiteUrl(VERSION, FILE)])
  })

  it('refuses a file whose sha512 does not match on either source, and keeps none of it', async () => {
    const tampered = Buffer.from(PAYLOAD)
    tampered[10] ^= 0xff
    const net = network({ [catalogSiteUrl(VERSION, FILE)]: tampered, [catalogGithubUrl(VERSION, FILE)]: tampered })
    const result = await downloadVerifiedInstaller({
      version: VERSION,
      asset: asset(),
      destDir: root,
      fetchStream: net,
      freeBytes: PLENTY,
    })
    expect(result).toMatchObject({ ok: false, failure: 'checksum-mismatch' })
    expect(readdirSync(root)).toEqual([])
  })

  it('takes GitHub’s copy when the download site serves a damaged file', async () => {
    const damaged = PAYLOAD.subarray(0, PAYLOAD.length - 100)
    const net = network({ [catalogSiteUrl(VERSION, FILE)]: damaged, [catalogGithubUrl(VERSION, FILE)]: PAYLOAD })
    const result = await downloadVerifiedInstaller({
      version: VERSION,
      asset: asset(),
      destDir: root,
      fetchStream: net,
      freeBytes: PLENTY,
    })
    expect(result).toMatchObject({ ok: true, source: 'github' })
  })

  it('does not start without room for the installer', async () => {
    const net = network({ [catalogSiteUrl(VERSION, FILE)]: PAYLOAD })
    const result = await downloadVerifiedInstaller({
      version: VERSION,
      asset: asset(),
      destDir: root,
      fetchStream: net,
      freeBytes: () => PAYLOAD.length,
    })
    expect(result).toMatchObject({ ok: false, failure: 'insufficient-space' })
    expect(net.calls).toEqual([])
  })

  it('stops when cancelled and removes the partial file', async () => {
    const controller = new AbortController()
    const net = network({ [catalogSiteUrl(VERSION, FILE)]: PAYLOAD })
    const result = await downloadVerifiedInstaller({
      version: VERSION,
      asset: asset(),
      destDir: root,
      fetchStream: net,
      freeBytes: PLENTY,
      signal: controller.signal,
      onProgress: () => controller.abort(),
    })
    expect(result).toMatchObject({ ok: false, cancelled: true })
    expect(readdirSync(root)).toEqual([])
    expect(net.calls).toHaveLength(1)
  })
})

describe('loadReleaseCatalog', () => {
  function catalogJson(assetUrl = catalogSiteUrl(VERSION, FILE)): string {
    return JSON.stringify({
      schemaVersion: 1,
      generatedAt: '2026-12-08T00:00:00Z',
      releases: [
        {
          version: VERSION,
          publishedAt: '2026-11-28T00:00:00Z',
          prerelease: false,
          grade: 'yellow',
          impacts: ['relogin-claude'],
          assets: { 'mac-arm64': asset({ url: assetUrl }) },
        },
      ],
    })
  }

  function texts(replies: Record<string, string | number | Error>): FetchText & { calls: string[] } {
    const calls: string[] = []
    const fetchText = (async (url: string) => {
      calls.push(url)
      const reply = replies[url] ?? 404
      if (reply instanceof Error) throw reply
      if (typeof reply === 'number') return { status: reply, body: '' }
      return { status: 200, body: reply }
    }) as FetchText & { calls: string[] }
    fetchText.calls = calls
    return fetchText
  }

  it('reads the download site first and caches what it read', async () => {
    const fetchText = texts({ [RELEASE_CATALOG_URL]: catalogJson() })
    const cachePath = join(root, 'release-catalog-cache.json')
    const result = await loadReleaseCatalog({ env: {}, fetchText, cachePath })
    expect(result).toMatchObject({ ok: true, source: 'site' })
    expect(result.catalog?.releases[0].version).toBe(VERSION)
    expect(fetchText.calls).toEqual([RELEASE_CATALOG_URL])
    expect(existsSync(cachePath)).toBe(true)
  })

  it.each([
    ['is unreachable', new Error('ENOTFOUND')],
    ['answers 500', 500],
    ['serves something that is not a catalog', '<html>oops</html>'],
  ])('falls back to GitHub when the download site %s', async (_label, siteReply) => {
    const fetchText = texts({ [RELEASE_CATALOG_URL]: siteReply, [RELEASE_CATALOG_GITHUB_URL]: catalogJson() })
    const result = await loadReleaseCatalog({ env: {}, fetchText, cachePath: join(root, 'c.json') })
    expect(result).toMatchObject({ ok: true, source: 'github' })
  })

  it('falls back to the last catalog it read when both sources fail', async () => {
    const cachePath = join(root, 'c.json')
    await loadReleaseCatalog({ env: {}, fetchText: texts({ [RELEASE_CATALOG_URL]: catalogJson() }), cachePath })
    const result = await loadReleaseCatalog({ env: {}, fetchText: texts({}), cachePath })
    expect(result).toMatchObject({ ok: true, source: 'cache', error: 'network' })
    expect(result.catalog?.releases).toHaveLength(1)
  })

  it('reports a network failure when nothing can be read', async () => {
    const result = await loadReleaseCatalog({ env: {}, fetchText: texts({}), cachePath: join(root, 'c.json') })
    expect(result).toMatchObject({ ok: false, error: 'network' })
  })

  it('reads a local test catalog from NAVIDE_RELEASE_CATALOG_URL instead of the real sources', async () => {
    const local = join(root, 'test-catalog.json')
    writeFileSync(local, catalogJson())
    const fetchText = texts({})
    const result = await loadReleaseCatalog({
      env: { NAVIDE_RELEASE_CATALOG_URL: `file://${local}` },
      fetchText,
      cachePath: join(root, 'c.json'),
    })
    expect(result).toMatchObject({ ok: true, source: 'site' })
    expect(fetchText.calls).toEqual([])
  })

  it('never caches a list read from NAVIDE_RELEASE_CATALOG_URL', async () => {
    const local = join(root, 'test-catalog.json')
    writeFileSync(local, catalogJson())
    const cachePath = join(root, 'c.json')
    await loadReleaseCatalog({ env: { NAVIDE_RELEASE_CATALOG_URL: `file://${local}` }, fetchText: texts({}), cachePath })
    expect(existsSync(cachePath)).toBe(false)
  })

  it('accepts only https and file in NAVIDE_RELEASE_CATALOG_URL', async () => {
    const fetchText = texts({ 'http://example.test/catalog.json': catalogJson() })
    const result = await loadReleaseCatalog({
      env: { NAVIDE_RELEASE_CATALOG_URL: 'http://example.test/catalog.json' },
      fetchText,
      cachePath: join(root, 'c.json'),
    })
    expect(result.ok).toBe(false)
    expect(fetchText.calls).toEqual([])
  })

  it('still accepts installers only from the official locations when the catalog is overridden', async () => {
    const local = join(root, 'test-catalog.json')
    writeFileSync(local, catalogJson('https://evil.example/releases/v0.2.50/Navide-0.2.50-arm64.zip'))
    const result = await loadReleaseCatalog({
      env: { NAVIDE_RELEASE_CATALOG_URL: `file://${local}` },
      fetchText: texts({}),
      cachePath: join(root, 'c.json'),
    })
    expect(result.catalog?.releases[0].assets['mac-arm64']).toBeUndefined()
  })
})

