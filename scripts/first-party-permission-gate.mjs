// Refuses to publish a new version of an App-bundled first-party plugin (one
// official-plugins.lock.json lists) that the App would hold as needs-approval
// against the version it bundles or the latest earlier version on the
// Registry, unless --allow-permission-change is passed. It asks the App's own
// rule (bundledUpdateNeedsApproval in src/main/plugins/bundledOfficialRefresh.ts:
// a different disclosure, risk or views), and also refuses a change to the
// manifest `permissions` (the system capabilities included) or `engines`.
//
//   node scripts/first-party-permission-gate.mjs [--allow-permission-change] <vsix> [<vsix> ...]
//
// An App that bundles the plugin refreshes it from the Marketplace only while
// the new version discloses exactly what the bundled copy does. A version that
// asks for more lands in needs-approval: it never updates on its own, and the
// user has to approve it by hand. scripts/publish-first-party-plugins.sh runs
// this before signing anything.
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

export const ALLOW_FLAG = '--allow-permission-change'

const GATED_FIELDS = ['permissions', 'engines']

export const IMPACT = [
  'Apps that bundle an earlier version will not update this plugin on their own:',
  'the bundled-plugin refresh sees different permissions, engines or views, holds the',
  'update as needs-approval, and the user must approve it by hand in the',
  'Marketplace. Navide 0.2.53 to 0.2.55 also download the package again on',
  'every refresh until it is approved.',
].join('\n')

// A list of plain values (system capabilities, hosts) is a set: its order
// grants nothing.
function canonical(value) {
  if (Array.isArray(value)) {
    const items = value.map(canonical)
    if (value.every((item) => item === null || typeof item !== 'object')) items.sort()
    return `[${items.join(',')}]`
  }
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${canonical(value[key])}`).join(',')}}`
  }
  return JSON.stringify(value)
}

function flatten(value, path, out) {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    for (const key of Object.keys(value)) flatten(value[key], `${path}.${key}`, out)
  } else {
    out.set(path, value)
  }
  return out
}

function describe(from, to) {
  const primitives = (value) => Array.isArray(value) && value.every((item) => item === null || typeof item !== 'object')
  if ((from === undefined || primitives(from)) && (to === undefined || primitives(to)) && (primitives(from) || primitives(to))) {
    const before = new Set((from ?? []).map(canonical))
    const after = new Set((to ?? []).map(canonical))
    const added = [...after].filter((item) => !before.has(item))
    const removed = [...before].filter((item) => !after.has(item))
    const parts = []
    if (added.length > 0) parts.push(`added ${added.join(', ')}`)
    if (removed.length > 0) parts.push(`removed ${removed.join(', ')}`)
    if (parts.length > 0) return parts.join('; ')
  }
  const show = (value) => (value === undefined ? '(none)' : canonical(value))
  return `${show(from)} -> ${show(to)}`
}

/** Each leaf of `permissions` and `engines` that differs between two
 *  manifests, as { path, change }. */
export function permissionChanges(from, to) {
  const changes = []
  for (const field of GATED_FIELDS) {
    const before = flatten(from?.[field], field, new Map())
    const after = flatten(to?.[field], field, new Map())
    for (const path of new Set([...before.keys(), ...after.keys()])) {
      const a = before.get(path)
      const b = after.get(path)
      if (canonical(a) !== canonical(b)) changes.push({ path, change: describe(a, b) })
    }
  }
  return changes.sort((a, b) => a.path.localeCompare(b.path))
}

/** The App's bundled-refresh decision between two raw manifests, from its
 *  own functions (`host`, see loadAppRules): { reason, lines }, where reason is
 *  null when the App would stage the update on its own. */
export function appRules(host) {
  return {
    compare(fromRaw, toRaw) {
      const read = (raw) => {
        const manifest = host.parseInstalledManifest(raw)
        return {
          id: manifest.id,
          version: manifest.version,
          disclosure: host.isManifestV2(manifest) ? host.computeDisclosure(manifest) : null,
          hasViews: host.manifestHasViews(manifest),
        }
      }
      const from = read(fromRaw)
      const to = read(toRaw)
      const reason = host.bundledUpdateNeedsApproval(from, { official: true, disclosure: to.disclosure, hasViews: to.hasViews }, host.diffDisclosure)
      const lines = []
      if (from.disclosure && to.disclosure) {
        const diff = host.diffDisclosure(from.disclosure, to.disclosure)
        for (const item of diff.added) lines.push(`disclosure: added ${item.kind} ${item.key}`)
        for (const item of diff.removed) lines.push(`disclosure: removed ${item.kind} ${item.key}`)
        if (diff.from.risk !== diff.to.risk) lines.push(`disclosure: risk ${diff.from.risk} -> ${diff.to.risk}`)
      }
      if (from.hasViews !== to.hasViews) lines.push(`views: ${from.hasViews ? 'has views' : 'no views'} -> ${to.hasViews ? 'has views' : 'no views'}`)
      return { reason, lines }
    },
  }
}

function compareVersions(a, b) {
  const parse = (version) => {
    const [core, prerelease] = version.split('+')[0].split(/-(.*)/s)
    return { parts: core.split('.').map(Number), prerelease }
  }
  const x = parse(a)
  const y = parse(b)
  for (let i = 0; i < 3; i += 1) {
    if (x.parts[i] !== y.parts[i]) return x.parts[i] - y.parts[i]
  }
  if (x.prerelease === y.prerelease) return 0
  if (x.prerelease === undefined) return 1
  if (y.prerelease === undefined) return -1
  return x.prerelease < y.prerelease ? -1 : 1
}

/** Checks the candidate manifests. Baselines come from `registry`:
 *  { versions(id) -> [{ version, yanked }] or null, manifest(id, version) };
 *  `app` is appRules(host). Returns { ok, report }, the text to print. */
export async function checkPermissionGate({ manifests, lock, registry, app, allowChange }) {
  const lines = []
  const baselineCache = new Map()
  const baseline = async (id, version) => {
    const key = `${id}@${version}`
    if (!baselineCache.has(key)) baselineCache.set(key, registry.manifest(id, version))
    return baselineCache.get(key)
  }
  let changed = false
  for (const manifest of manifests) {
    const { id, version } = manifest
    if (!lock.plugins[id]) {
      lines.push(`${id} ${version}: not bundled with the App, no permission gate`)
      continue
    }
    const baselines = new Map([[lock.plugins[id].version, 'bundled with the App']])
    const published = (await registry.versions(id)) ?? []
    const previous = published
      .filter((row) => !row.yanked && compareVersions(row.version, version) < 0)
      .map((row) => row.version)
      .sort(compareVersions)
      .pop()
    if (previous !== undefined) {
      const label = 'previous version on the Registry'
      baselines.set(previous, baselines.has(previous) ? `${baselines.get(previous)}, ${label}` : label)
    }
    for (const [baseVersion, label] of baselines) {
      if (baseVersion === version) continue
      const before = await baseline(id, baseVersion)
      const changes = permissionChanges(before, manifest)
      const verdict = app.compare(before, manifest)
      if (changes.length === 0 && verdict.reason === null) {
        lines.push(`${id} ${version}: permissions, engines and views match ${baseVersion} (${label})`)
        continue
      }
      changed = true
      lines.push(`${id} ${version}: differs from ${baseVersion} (${label}):`)
      if (verdict.reason !== null) lines.push(`    the App holds it as needs-approval: ${verdict.reason}`)
      for (const line of verdict.lines) lines.push(`    ${line}`)
      for (const { path, change } of changes) lines.push(`    ${path}: ${change}`)
    }
  }
  if (!changed) return { ok: true, report: lines.join('\n') }
  lines.push('', IMPACT, '')
  if (allowChange) {
    lines.push(`WARNING: publishing anyway (${ALLOW_FLAG}).`)
    return { ok: true, report: lines.join('\n') }
  }
  lines.push(`refusing: re-run with ${ALLOW_FLAG} once the change is intended and the user agreed to it.`)
  return { ok: false, report: lines.join('\n') }
}

export function readPackageManifest(vsix) {
  return JSON.parse(execFileSync('python3', ['-c', `import sys, zipfile
sys.stdout.write(zipfile.ZipFile(sys.argv[1]).read("manifest.json").decode("utf-8"))`, vsix], { encoding: 'utf8' }))
}

function registryClient(registryUrl) {
  const base = (id) => {
    const [namespace, name] = id.split('.')
    return `${registryUrl}/api/extensions/${namespace}/${name}`
  }
  const details = new Map()
  const detail = async (id) => {
    if (!details.has(id)) {
      details.set(id, fetch(base(id)).then(async (response) => {
        if (response.status === 404) return null
        if (!response.ok) throw new Error(`HTTP ${response.status} from ${base(id)}`)
        return response.json()
      }))
    }
    return details.get(id)
  }
  return {
    async versions(id) {
      return (await detail(id))?.versions ?? null
    },
    async manifest(id, version) {
      const row = ((await detail(id))?.versions ?? []).find((entry) => entry.version === version)
      if (!row) throw new Error(`${id} ${version} is not on the Registry at ${registryUrl}`)
      const url = row.target === 'universal'
        ? `${base(id)}/${version}/download`
        : `${base(id)}/${version}/download?target=${encodeURIComponent(row.target)}`
      const response = await fetch(url)
      if (!response.ok) throw new Error(`HTTP ${response.status} from ${url}`)
      const bytes = Buffer.from(await response.arrayBuffer())
      return JSON.parse(execFileSync('python3', ['-c', `import io, sys, zipfile
sys.stdout.write(zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())).read("manifest.json").decode("utf-8"))`], { input: bytes, encoding: 'utf8' }))
    },
  }
}

// The App's rule is TypeScript: bundle the modules it needs, as
// scripts/stage-official-plugin-artifacts.mjs does. None touches electron.
export async function loadAppRules(root) {
  const { build } = await import('vite')
  const directory = mkdtempSync(join(tmpdir(), 'navide-permission-gate-'))
  try {
    const entry = join(directory, 'entry.ts')
    writeFileSync(entry, [
      `export { bundledUpdateNeedsApproval } from ${JSON.stringify(join(root, 'src/main/plugins/bundledOfficialRefresh.ts'))}`,
      `export { computeDisclosure, diffDisclosure } from ${JSON.stringify(join(root, 'src/shared/pluginDisclosure.ts'))}`,
      `export { isManifestV2, manifestHasViews, parseInstalledManifest } from ${JSON.stringify(join(root, 'src/main/plugins/pluginManifest.ts'))}`,
    ].join('\n'))
    const output = await build({
      configFile: false,
      logLevel: 'error',
      root,
      plugins: [{
        name: 'electron-unavailable',
        enforce: 'pre',
        resolveId: (id) => (id === 'electron' ? '\0electron-unavailable' : undefined),
        load: (id) => (id === '\0electron-unavailable' ? { code: 'export default {}', syntheticNamedExports: true } : undefined),
      }],
      build: { ssr: entry, write: false, rollupOptions: { external: [/^node:/] } },
    })
    const file = join(directory, 'host.mjs')
    writeFileSync(file, (Array.isArray(output) ? output[0] : output).output[0].code)
    return appRules(await import(pathToFileURL(file).href))
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
}

async function main(argv) {
  const allowChange = argv.includes(ALLOW_FLAG)
  const packages = argv.filter((argument) => argument !== ALLOW_FLAG)
  if (packages.length === 0) throw new Error(`usage: first-party-permission-gate.mjs [${ALLOW_FLAG}] <vsix> [<vsix> ...]`)
  const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
  const lock = JSON.parse(readFileSync(join(root, 'official-plugins.lock.json'), 'utf8'))
  const { ok, report } = await checkPermissionGate({
    manifests: packages.map(readPackageManifest),
    lock,
    registry: registryClient(lock.registry),
    app: await loadAppRules(root),
    allowChange,
  })
  ;(ok ? console.log : console.error)(report)
  return ok ? 0 : 1
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv.slice(2)).then((code) => { process.exitCode = code }, (error) => {
    console.error(`refusing: the permission gate could not run: ${error instanceof Error ? error.message : String(error)}`)
    process.exitCode = 1
  })
}
