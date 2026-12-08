import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import {
  BOUNDARIES_PATH,
  buildCatalog,
  gradeFor,
  installModeFor,
  parseLatestYml,
  type CatalogBoundaries,
  type GithubRelease,
  type LatestYmlEntry,
} from '../../scripts/build-release-catalog.mjs'
import { parseReleaseCatalog } from '../../src/shared/releaseCatalog'

const boundaries = JSON.parse(readFileSync(BOUNDARIES_PATH, 'utf8')) as CatalogBoundaries
// Fake checksums, built at runtime.
const sha = (seed: string): string => seed.repeat(86).slice(0, 86) + '=='

function release(tag: string, names: string[], extra: Partial<GithubRelease> = {}): GithubRelease {
  return {
    tag_name: tag,
    draft: false,
    prerelease: false,
    published_at: '2026-12-01T00:00:00Z',
    assets: names.map((name) => ({ name, size: 100 })),
    ...extra,
  }
}

function entries(names: string[]): LatestYmlEntry[] {
  return names.map((url, i) => ({ url, sha512: sha(String.fromCharCode(65 + i)), size: 100 }))
}

const FULL = (v: string): string[] => [
  `Navide-${v}-arm64.zip`,
  `Navide-${v}-arm64.dmg`,
  `Navide-${v}-win-x64.exe`,
  `Navide-${v}-win-arm64.exe`,
  `Navide-${v}-x86_64.AppImage`,
  `Navide-${v}-amd64.deb`,
]

describe('parseLatestYml', () => {
  it('reads the files list of an electron-builder manifest', () => {
    const text = [
      'version: 0.2.54',
      'files:',
      '  - url: Navide-0.2.54-x86_64.AppImage',
      `    sha512: ${sha('a')}`,
      '    size: 271405510',
      '    blockMapSize: 288714',
      '  - url: Navide-0.2.54-amd64.deb',
      `    sha512: ${sha('b')}`,
      '    size: 238705808',
      'path: Navide-0.2.54-x86_64.AppImage',
      `sha512: ${sha('a')}`,
      "releaseDate: '2026-12-06T16:50:21.577Z'",
    ].join('\n')
    expect(parseLatestYml(text)).toEqual([
      { url: 'Navide-0.2.54-x86_64.AppImage', sha512: sha('a'), size: 271405510 },
      { url: 'Navide-0.2.54-amd64.deb', sha512: sha('b'), size: 238705808 },
    ])
  })
})

describe('boundaries', () => {
  it('grades the proposal boundaries', () => {
    expect(gradeFor('0.2.54', boundaries)).toEqual({ grade: 'green', impacts: [] })
    expect(gradeFor('0.2.53', boundaries)).toEqual({ grade: 'yellow', impacts: ['finished-schedules-may-rerun'] })
    expect(gradeFor('0.2.50', boundaries)).toEqual({
      grade: 'yellow',
      impacts: ['relogin-claude', 'finished-schedules-may-rerun'],
    })
    // Red runs on separate data, so the warnings about current data are left out.
    expect(gradeFor('0.2.13', boundaries)).toEqual({ grade: 'red', impacts: ['separate-data'] })
    expect(gradeFor('0.1.49', boundaries)).toEqual({ grade: 'red', impacts: ['separate-data', 'manual-install'] })
    expect(gradeFor('0.1.50', boundaries)).toEqual({ grade: 'red', impacts: ['separate-data'] })
  })

  it('marks unsigned macOS builds and every deb as manual', () => {
    expect(installModeFor('mac-arm64', '0.1.49', boundaries)).toBe('manual')
    expect(installModeFor('mac-arm64', '0.1.50', boundaries)).toBe('auto')
    expect(installModeFor('linux-deb', '0.2.54', boundaries)).toBe('manual')
    expect(installModeFor('linux-appimage', '0.2.54', boundaries)).toBe('auto')
  })
})

describe('buildCatalog', () => {
  const releases = [
    release('v0.2.55', FULL('0.2.55'), { draft: true, published_at: null }),
    release('v0.2.54', FULL('0.2.54')),
    release('v0.2.2', FULL('0.2.2').filter((n) => !n.includes('win-arm64'))),
    release('v0.1.45', ['Navide-0.1.45-arm64.zip', 'Navide-0.1.45-arm64.dmg'], { prerelease: true }),
    release('plugin-packages-1.0.3', ['x.tgz']),
  ]
  const manifests = new Map(releases.map((r) => [r.tag_name, entries(r.assets.map((a) => a.name))]))

  it('builds a catalog the App accepts as it is', () => {
    const { catalog, warnings } = buildCatalog({
      releases,
      manifests,
      boundaries,
      generatedAt: '2026-12-08T02:00:00Z',
      tag: 'v0.2.55',
    })
    expect(warnings).toEqual([])
    expect(catalog.releases.map((r) => r.version)).toEqual(['0.2.55', '0.2.54', '0.2.2', '0.1.45'])
    const parsed = parseReleaseCatalog(JSON.stringify(catalog))
    expect(parsed.ok && parsed.warnings).toEqual([])

    const [draft, latest, old, preview] = catalog.releases
    expect(draft.publishedAt).toBe('2026-12-08T02:00:00Z')
    expect(Object.keys(latest.assets)).toHaveLength(5)
    expect(latest.assets['mac-arm64']).toMatchObject({ fileName: 'Navide-0.2.54-arm64.zip', install: 'auto' })
    expect(latest.assets['linux-deb']?.install).toBe('manual')
    expect(old.assets['win-arm64']).toBeUndefined()
    expect(preview).toMatchObject({ prerelease: true, grade: 'red' })
    expect(preview.assets).toEqual({
      'mac-arm64': expect.objectContaining({ fileName: 'Navide-0.1.45-arm64.dmg', install: 'manual' }),
    })
  })

  it('leaves out versions above the tag and drafts of other tags', () => {
    const { catalog } = buildCatalog({ releases, manifests, boundaries, generatedAt: '2026-12-08T02:00:00Z', tag: 'v0.2.54' })
    expect(catalog.releases[0].version).toBe('0.2.54')
    const untagged = buildCatalog({ releases, manifests, boundaries, generatedAt: '2026-12-08T02:00:00Z' })
    expect(untagged.catalog.releases[0].version).toBe('0.2.54')
  })

  it('warns instead of guessing when a checksum is missing or a size differs', () => {
    const broken = new Map(manifests)
    broken.set('v0.2.54', entries(FULL('0.2.54')).filter((e) => !e.url.endsWith('.deb')))
    broken.set('v0.2.2', entries(FULL('0.2.2')).map((e) => (e.url.endsWith('.AppImage') ? { ...e, size: 99 } : e)))
    const { catalog, warnings } = buildCatalog({ releases, manifests: broken, boundaries, generatedAt: '2026-12-08T02:00:00Z' })
    expect(warnings).toEqual([
      'v0.2.54: Navide-0.2.54-amd64.deb is not in latest*.yml, left out',
      'v0.2.2: Navide-0.2.2-x86_64.AppImage size differs between latest*.yml and GitHub, left out',
    ])
    expect(catalog.releases[0].assets['linux-deb']).toBeUndefined()
  })
})
