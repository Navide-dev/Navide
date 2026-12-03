// Records the official plugins the App installer bundles in
// official-plugins.lock.json: each plugin's version and the sha256 of every
// target package the Registry publishes for it. The build
// (scripts/stage-official-plugin-artifacts.mjs) stages exactly these bytes and
// refuses anything else, so a build is reproducible; it never picks a newer
// version on its own.
//
//   node scripts/update-official-plugin-lock.mjs                   re-record the current versions
//   node scripts/update-official-plugin-lock.mjs navide.plans@1.2.1 [<id>@<version> ...]
//
// It also raises the matching entry in src/main/plugins/officialPluginVersions.ts,
// which the App reads at run time. The build still verifies every package
// against the Registry's signatures; this only fixes which bytes it accepts.
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const repositoryRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const lockPath = join(repositoryRoot, 'official-plugins.lock.json')
const versionsPath = join(repositoryRoot, 'src/main/plugins/officialPluginVersions.ts')

const lock = JSON.parse(readFileSync(lockPath, 'utf8'))
const requested = new Map(process.argv.slice(2).map((argument) => {
  const match = /^([a-z0-9-]+\.[a-z0-9-]+)@(\d+\.\d+\.\d+)$/.exec(argument)
  if (!match) throw new Error(`expected <id>@<version>, got ${argument}`)
  if (!lock.plugins[match[1]]) throw new Error(`${match[1]} is not in official-plugins.lock.json`)
  return [match[1], match[2]]
}))

async function fetchOk(url) {
  const response = await fetch(url)
  if (!response.ok) throw new Error(`HTTP ${response.status} from ${url}`)
  return response
}

let versionsSource = readFileSync(versionsPath, 'utf8')
for (const [id, entry] of Object.entries(lock.plugins)) {
  const version = requested.get(id) ?? entry.version
  const [namespace, name] = id.split('.')
  const base = `${lock.registry}/api/extensions/${namespace}/${name}`
  const detail = await (await fetchOk(base)).json()
  const rows = detail.versions.filter((row) => row.version === version && !row.yanked)
  if (rows.length === 0) throw new Error(`${id} ${version} is not on the Registry at ${lock.registry}`)
  const artifacts = {}
  for (const row of [...rows].sort((a, b) => a.target.localeCompare(b.target))) {
    const download = row.target === 'universal'
      ? `${base}/${version}/download`
      : `${base}/${version}/download?target=${encodeURIComponent(row.target)}`
    const bytes = new Uint8Array(await (await fetchOk(download)).arrayBuffer())
    const sha256 = createHash('sha256').update(bytes).digest('hex')
    if (sha256 !== row.package_digest) {
      throw new Error(`${id} ${version} (${row.target}): downloaded sha256 ${sha256} does not match the Registry's ${row.package_digest}`)
    }
    artifacts[row.target] = sha256
  }
  lock.plugins[id] = { version, artifacts }
  const pin = new RegExp(`('${id.replace('.', '\\.')}': ')[^']+(')`)
  if (!pin.test(versionsSource)) throw new Error(`${id} has no entry in src/main/plugins/officialPluginVersions.ts`)
  versionsSource = versionsSource.replace(pin, `$1${version}$2`)
  console.log(`${id} ${version}: ${Object.keys(artifacts).join(', ')}`)
}

writeFileSync(lockPath, `${JSON.stringify(lock, null, 2)}\n`)
writeFileSync(versionsPath, versionsSource)
