import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import {
  BOUNDARIES_PATH,
  DMG_OVERRIDES_PATH,
  buildCatalog,
  correctMacManifest,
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
    expect(gradeFor('0.2.60', boundaries)).toEqual({ grade: 'green', impacts: [] })
    // Going back below 0.2.60 on current data: both serious impacts, always.
    const back = ['minimax-chats-deleted', 'claude-panes-to-api-key']
    expect(gradeFor('0.2.59', boundaries)).toEqual({ grade: 'yellow', impacts: back })
    expect(gradeFor('0.2.58', boundaries)).toEqual({ grade: 'yellow', impacts: back })
    expect(gradeFor('0.2.57', boundaries)).toEqual({ grade: 'yellow', impacts: ['relogin-other-clis', 'unbind-group-channels', ...back] })
    expect(gradeFor('0.2.54', boundaries)).toEqual({ grade: 'yellow', impacts: ['relogin-other-clis', 'unbind-group-channels', ...back] })
    expect(gradeFor('0.2.53', boundaries)).toEqual({
      grade: 'yellow',
      impacts: ['finished-schedules-may-rerun', 'relogin-other-clis', 'unbind-group-channels', ...back],
    })
    expect(gradeFor('0.2.50', boundaries)).toEqual({
      grade: 'yellow',
      impacts: ['relogin-claude', 'finished-schedules-may-rerun', 'relogin-other-clis', 'unbind-group-channels', ...back],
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

describe('DMG entries that repeat the ZIP in latest-mac.yml', () => {
  // v0.1.65-v0.1.75 shipped such manifests; v0.1.45 stands in here because
  // the catalog offers its DMG (manual install), so the corrected value shows.
  const zip = { url: 'Navide-0.1.45-arm64.zip', sha512: sha('Z'), size: 100 }
  const badDmg = { url: 'Navide-0.1.45-arm64.dmg', sha512: sha('Z'), size: 100 }
  const githubRelease = release('v0.1.45', ['Navide-0.1.45-arm64.zip', 'Navide-0.1.45-arm64.dmg'], {
    assets: [
      { name: 'Navide-0.1.45-arm64.zip', size: 100 },
      { name: 'Navide-0.1.45-arm64.dmg', size: 77 },
    ],
  })
  const build = (dmgOverrides: Record<string, { sha512: string; size: number }>) =>
    buildCatalog({
      releases: [githubRelease],
      manifests: new Map([['v0.1.45', [zip, badDmg]]]),
      boundaries,
      generatedAt: '2026-12-08T02:00:00Z',
      dmgOverrides,
    })

  it('takes the DMG sha512 and size from the overrides', () => {
    const { catalog, warnings } = build({ '0.1.45': { sha512: sha('D'), size: 77 } })
    expect(warnings).toEqual([])
    expect(catalog.releases[0].assets['mac-arm64']).toMatchObject({
      fileName: 'Navide-0.1.45-arm64.dmg',
      sha512: sha('D'),
      size: 77,
      install: 'manual',
    })
  })

  it('refuses the version when the overrides do not cover it', () => {
    const { catalog, warnings } = build({})
    expect(warnings).toEqual([
      "v0.1.45: Navide-0.1.45-arm64.dmg repeats the zip's sha512 in latest-mac.yml and has no entry in release-dmg-overrides.json",
    ])
    expect(catalog.releases).toEqual([])
  })

  it('leaves a correct manifest alone, overrides or not', () => {
    const goodDmg = { ...badDmg, sha512: sha('G'), size: 77 }
    const entries = [zip, goodDmg]
    expect(correctMacManifest('0.1.45', entries, { '0.1.45': { sha512: sha('D'), size: 1 } })).toEqual({ entries })
    expect(correctMacManifest('0.1.45', entries, {})).toEqual({ entries })
  })

  it('ships overrides for exactly v0.1.65-v0.1.75', () => {
    const overrides = JSON.parse(readFileSync(DMG_OVERRIDES_PATH, 'utf8')) as Record<string, { sha512: string; size: number }>
    expect(Object.keys(overrides)).toEqual(Array.from({ length: 11 }, (_, i) => `0.1.${65 + i}`))
    for (const { sha512, size } of Object.values(overrides)) {
      expect(sha512).toMatch(/^[A-Za-z0-9+/]{86}==$/)
      expect(Number.isSafeInteger(size) && size > 0).toBe(true)
    }
    expect(overrides['0.1.75'].size).toBe(154672028)
  })
})
