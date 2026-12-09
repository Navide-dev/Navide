#!/usr/bin/env node
// Build release-catalog.json: every published App version, its compatibility
// grade, and each platform's installer with the sha512 electron-builder wrote
// into latest*.yml. The App reads it to offer "install another version".
//
//   node --experimental-strip-types scripts/build-release-catalog.mjs --out release-catalog.json
//   node --experimental-strip-types scripts/build-release-catalog.mjs --tag v0.2.55 --out release-catalog.json
//
// Sources: GitHub Releases (`gh api`) for versions, dates, the prerelease flag
// and asset sizes; each release's latest*.yml (`gh release download`) for
// sha512 (with the known-bad DMG entries corrected from
// scripts/release-dmg-overrides.json). Grades and impacts come from
// scripts/release-catalog-boundaries.json.
// With --tag, versions newer than the tag are left out and the tag's release
// is included while it is still a draft (release.yml builds the catalog
// before publishing). The output is checked with the App's own parser
// (src/shared/releaseCatalog.ts) and refused if it drops anything.
//
// Offline inputs, for tests and reruns: --releases-json <file> holds the
// `gh api .../releases` array; --manifests-dir <dir> holds <dir>/<tag>/latest*.yml.
// --generated-at fixes the timestamp. Format: src/shared/releaseCatalog.ts.

import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  RELEASE_CATALOG_SCHEMA_VERSION,
  catalogGithubUrl,
  catalogSiteUrl,
  compareCatalogVersions,
  parseReleaseCatalog,
} from '../src/shared/releaseCatalog.ts'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
export const BOUNDARIES_PATH = join(ROOT, 'scripts', 'release-catalog-boundaries.json')
export const DMG_OVERRIDES_PATH = join(ROOT, 'scripts', 'release-dmg-overrides.json')
const REPO = 'Navide-dev/Navide'
const TAG_RE = /^v(\d+\.\d+\.\d+)$/
const MANIFESTS = ['latest-mac.yml', 'latest.yml', 'latest-linux.yml']
const GRADE_RANK = { green: 0, yellow: 1, red: 2 }

/** Installer file-name suffix per catalog platform; macOS has one per install mode. */
const PLATFORM_SUFFIX = {
  'mac-arm64': { auto: '-arm64.zip', manual: '-arm64.dmg' },
  'win-x64': { auto: '-win-x64.exe', manual: '-win-x64.exe' },
  'win-arm64': { auto: '-win-arm64.exe', manual: '-win-arm64.exe' },
  'linux-appimage': { auto: '-x86_64.AppImage', manual: '-x86_64.AppImage' },
  'linux-deb': { auto: '-amd64.deb', manual: '-amd64.deb' },
}

/** The `files:` list of an electron-builder latest*.yml: [{ url, sha512, size }]. */
export function parseLatestYml(text) {
  const files = []
  let inFiles = false
  let current = null
  for (const line of text.replace(/\r\n/g, '\n').split('\n')) {
    if (/^files:\s*$/.test(line)) {
      inFiles = true
      continue
    }
    if (!inFiles) continue
    if (/^\S/.test(line)) break
    const item = /^\s*-\s+(\w+):\s*(.*)$/.exec(line)
    const field = item ?? /^\s+(\w+):\s*(.*)$/.exec(line)
    if (!field) continue
    if (item) {
      current = {}
      files.push(current)
    }
    if (!current) continue
    const value = field[2].trim().replace(/^'(.*)'$/, '$1')
    current[field[1]] = field[1] === 'size' ? Number(value) : value
  }
  return files
    .filter((f) => typeof f.url === 'string' && typeof f.sha512 === 'string')
    .map(({ url, sha512, size }) => ({ url, sha512, size }))
}

/**
 * v0.1.65-v0.1.75 shipped a latest-mac.yml whose DMG entry repeats the ZIP's
 * sha512 and size; the DMG files themselves are fine. A DMG entry with the
 * ZIP's sha512 is therefore a manifest error: its values come from
 * scripts/release-dmg-overrides.json ({ version: { sha512, size } }, taken
 * from the DMG after checking GitHub's own sha256 digest), and a version
 * missing there is an error, never trusted as written.
 */
export function correctMacManifest(version, entries, overrides) {
  const zip = entries.find((e) => e.url.endsWith(`-${version}-arm64.zip`))
  const dmg = entries.find((e) => e.url.endsWith(`-${version}-arm64.dmg`))
  if (!zip || !dmg || zip.sha512 !== dmg.sha512) return { entries }
  const override = overrides[version]
  if (!override) {
    return { entries, error: `${dmg.url} repeats the zip's sha512 in latest-mac.yml and has no entry in release-dmg-overrides.json` }
  }
  return { entries: entries.map((e) => (e === dmg ? { url: dmg.url, sha512: override.sha512, size: override.size } : e)) }
}

/**
 * Grade and impacts of `version` under the boundary rules: the most severe
 * grade that applies, and the impacts of the rules at that grade plus the
 * rules that carry no grade. A red version runs on separate data, so the
 * yellow warnings about current data do not apply to it.
 */
export function gradeFor(version, boundaries) {
  const applying = boundaries.rules.filter((rule) => compareCatalogVersions(version, rule.below) < 0)
  let grade = 'green'
  for (const rule of applying) {
    if (rule.grade && GRADE_RANK[rule.grade] > GRADE_RANK[grade]) grade = rule.grade
  }
  const impacts = []
  for (const rule of applying) {
    if (rule.grade && rule.grade !== grade) continue
    for (const code of rule.impacts ?? []) if (!impacts.includes(code)) impacts.push(code)
  }
  return { grade, impacts }
}

export function installModeFor(platform, version, boundaries) {
  const manual = boundaries.manualInstall.some(
    (rule) => rule.platform === platform && (!rule.below || compareCatalogVersions(version, rule.below) < 0),
  )
  return manual ? 'manual' : 'auto'
}

/**
 * releases: the GitHub API release objects. manifests: tag -> concatenated
 * latest*.yml entries. Returns { catalog, warnings }.
 */
export function buildCatalog({ releases, manifests, boundaries, generatedAt, tag, dmgOverrides = {} }) {
  const capVersion = tag ? TAG_RE.exec(tag)?.[1] : undefined
  if (tag && !capVersion) throw new Error(`not a release tag: ${tag}`)
  const warnings = []
  const rows = []
  for (const release of releases) {
    const version = TAG_RE.exec(release.tag_name)?.[1]
    if (!version) continue
    if (capVersion && compareCatalogVersions(version, capVersion) > 0) continue
    if (release.draft && release.tag_name !== tag) continue
    const corrected = correctMacManifest(version, manifests.get(release.tag_name) ?? [], dmgOverrides)
    if (corrected.error) {
      warnings.push(`${release.tag_name}: ${corrected.error}`)
      continue
    }
    const entries = corrected.entries
    const assetSizes = new Map(release.assets.map((a) => [a.name, a.size]))
    const assets = {}
    for (const [platform, suffixes] of Object.entries(PLATFORM_SUFFIX)) {
      const install = installModeFor(platform, version, boundaries)
      const fileName = [...assetSizes.keys()].find((name) => name.endsWith(`-${version}${suffixes[install]}`))
      if (!fileName) continue
      const entry = entries.find((e) => e.url === fileName)
      if (!entry) {
        warnings.push(`${release.tag_name}: ${fileName} is not in latest*.yml, left out`)
        continue
      }
      if (entry.size !== assetSizes.get(fileName)) {
        warnings.push(`${release.tag_name}: ${fileName} size differs between latest*.yml and GitHub, left out`)
        continue
      }
      assets[platform] = {
        fileName,
        url: catalogSiteUrl(version, fileName),
        githubUrl: catalogGithubUrl(version, fileName),
        sha512: entry.sha512,
        size: entry.size,
        install,
      }
    }
    if (Object.keys(assets).length === 0) warnings.push(`${release.tag_name}: no installer found`)
    rows.push({
      version,
      // A draft has no publish time yet; it is published right after this runs.
      publishedAt: release.published_at ?? generatedAt,
      prerelease: Boolean(release.prerelease),
      ...gradeFor(version, boundaries),
      assets,
    })
  }
  rows.sort((a, b) => compareCatalogVersions(b.version, a.version))
  if (capVersion && rows[0]?.version !== capVersion) warnings.push(`${tag} itself is not among the releases`)
  return {
    catalog: { schemaVersion: RELEASE_CATALOG_SCHEMA_VERSION, generatedAt, releases: rows },
    warnings,
  }
}

// One call never takes this long; a hung one fails the build instead of
// holding the mirror job until its step timeout.
const GH_TIMEOUT_MS = 60_000

function gh(args) {
  return execFileSync('gh', args, { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, timeout: GH_TIMEOUT_MS })
}

function fetchReleases() {
  // --slurp joins the pages into one array of pages.
  return JSON.parse(gh(['api', '--paginate', '--slurp', `repos/${REPO}/releases?per_page=100`])).flat()
}

function readManifests(dir) {
  const text = MANIFESTS.filter((name) => existsSync(join(dir, name)))
    .map((name) => readFileSync(join(dir, name), 'utf8'))
  return text.flatMap(parseLatestYml)
}

function loadManifests(releases, manifestsDir) {
  const manifests = new Map()
  const scratch = manifestsDir ? null : mkdtempSync(join(tmpdir(), 'release-catalog-'))
  try {
    for (const release of releases) {
      if (!TAG_RE.test(release.tag_name)) continue
      let dir
      if (manifestsDir) {
        dir = join(manifestsDir, release.tag_name)
        if (!existsSync(dir)) continue
      } else {
        dir = join(scratch, release.tag_name)
        const names = release.assets.map((a) => a.name).filter((name) => MANIFESTS.includes(name))
        if (names.length === 0) continue
        gh(['release', 'download', release.tag_name, '--repo', REPO, '--dir', dir,
          ...names.flatMap((name) => ['--pattern', name])])
      }
      manifests.set(release.tag_name, readManifests(dir))
    }
  } finally {
    if (scratch) rmSync(scratch, { recursive: true, force: true })
  }
  return manifests
}

function parseArgs(argv) {
  const args = {}
  for (let i = 0; i < argv.length; i++) {
    const key = argv[i]
    if (!key.startsWith('--')) throw new Error(`unexpected argument: ${key}`)
    args[key.slice(2)] = argv[++i]
  }
  return args
}

function main() {
  const args = parseArgs(process.argv.slice(2))
  if (!args.out) throw new Error('--out <file> is required')
  const boundaries = JSON.parse(readFileSync(args.boundaries ?? BOUNDARIES_PATH, 'utf8'))
  const dmgOverrides = JSON.parse(readFileSync(args['dmg-overrides'] ?? DMG_OVERRIDES_PATH, 'utf8'))
  const releases = args['releases-json']
    ? JSON.parse(readFileSync(args['releases-json'], 'utf8'))
    : fetchReleases()
  const manifests = loadManifests(releases, args['manifests-dir'])
  const generatedAt = args['generated-at'] ?? new Date().toISOString()
  const { catalog, warnings } = buildCatalog({ releases, manifests, boundaries, generatedAt, tag: args.tag, dmgOverrides })

  const parsed = parseReleaseCatalog(JSON.stringify(catalog))
  if (!parsed.ok) warnings.push(`the App's parser refuses the catalog: ${parsed.detail}`)
  else warnings.push(...parsed.warnings.map((w) => `the App's parser drops ${w}`))
  for (const warning of warnings) console.error(`warning: ${warning}`)
  if (warnings.length > 0) {
    console.error(`release catalog not written: ${warnings.length} problem(s)`)
    process.exit(1)
  }

  writeFileSync(args.out, `${JSON.stringify(catalog, null, 2)}\n`)
  const counts = { green: 0, yellow: 0, red: 0 }
  for (const row of catalog.releases) counts[row.grade]++
  console.log(`${args.out}: ${catalog.releases.length} versions (green ${counts.green}, yellow ${counts.yellow}, red ${counts.red})`)
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  try {
    main()
  } catch (error) {
    console.error(error instanceof Error ? error.message : error)
    process.exit(1)
  }
}

