import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

async function fetchOk(fetchImpl, url, what) {
  const response = await fetchImpl(url)
  if (!response.ok) throw new Error(`${what}: HTTP ${response.status} from ${url}`)
  return response
}

const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex')

function readCachedCopy(cacheDirectory) {
  try {
    return {
      detail: JSON.parse(readFileSync(join(cacheDirectory, 'detail.json'), 'utf8')),
      bytes: new Uint8Array(readFileSync(join(cacheDirectory, 'package.vsix'))),
    }
  } catch {
    return null
  }
}

/** The pinned version of a Registry-sourced plugin, downloaded (or read from
 *  the cache) and verified; throws when the Registry does not have it.
 *  scripts/stage-official-plugin-artifacts.mjs supplies the context. */
export async function verifiedRegistryArtifact(context, { id, target }) {
  const { host, lock, cacheRoot, allowOfflineCache, forceRegistry, rootKeyPem } = context
  const fetchImpl = context.fetch ?? fetch
  const registryUrl = lock.registry
  const version = lock.plugins[id]?.version
  if (!version) throw new Error(`${id} has no entry in official-plugins.lock.json`)
  // The App looks its bundled copy up by the version it was built with.
  if (host.OFFICIAL_PLUGIN_VERSIONS[id] !== version) {
    throw new Error(`${id}: official-plugins.lock.json locks ${version} but src/main/plugins/officialPluginVersions.ts pins ${host.OFFICIAL_PLUGIN_VERSIONS[id]}; run node scripts/update-official-plugin-lock.mjs ${id}@<version>`)
  }
  const lockedDigest = lock.plugins[id].artifacts?.[target]
  if (!lockedDigest) {
    throw new host.OfficialArtifactMissingError(`${id} ${version} (${target}) has no sha256 in official-plugins.lock.json; run node scripts/update-official-plugin-lock.mjs`)
  }
  const [namespace, name] = id.split('.')
  const base = `${registryUrl}/api/extensions/${namespace}/${name}`
  const cacheDirectory = join(cacheRoot, id, version, target)
  const verify = (detail, bytes) => host.verifyOfficialArtifact({
    id, version, target, registryUrl, detail, bytes,
    rootKeyPem,
    hostTarget: host.currentPluginHostTarget(),
  })
  // A cached copy with the bytes the lock pins that still verifies (trust
  // metadata unexpired) builds without asking the Registry. release.sh's
  // --check-registry always asks it, so a version yanked since never ships.
  if (!forceRegistry) {
    const cached = readCachedCopy(cacheDirectory)
    if (cached && sha256(cached.bytes) === lockedDigest) {
      try {
        return { version, ...cached, ...verify(cached.detail, cached.bytes) }
      } catch {
        // Expired or no longer valid: ask the Registry below.
      }
    }
  }
  let detail
  let bytes
  try {
    detail = await (await fetchOk(fetchImpl, base, `${id} listing`)).json()
    // Fails with the versions the Registry does have before anything downloads.
    host.selectOfficialVersion(detail, id, version, target, registryUrl)
    // A platform build is one of several artifacts of its version: the Registry
    // serves it by target, as the App's installer asks (pluginInstaller.ts).
    const download = target === 'universal'
      ? `${base}/${version}/download`
      : `${base}/${version}/download?target=${encodeURIComponent(target)}`
    bytes = new Uint8Array(await (await fetchOk(fetchImpl, download, `${id} ${version} download`)).arrayBuffer())
  } catch (error) {
    if (error instanceof host.OfficialArtifactMissingError) throw error
    if (!allowOfflineCache) {
      throw new Error(`${id} ${version}: the Registry is unreachable (${error.message}); set NAVIDE_OFFICIAL_PLUGIN_OFFLINE=1 to build from the verified copy in ${cacheDirectory}`)
    }
    if (!existsSync(join(cacheDirectory, 'package.vsix'))) {
      throw new Error(`${id} ${version}: the Registry is unreachable and ${cacheDirectory} holds no verified copy (${error.message})`)
    }
    console.warn(`${id} ${version}: the Registry is unreachable (${error.message}); using the copy in ${cacheDirectory}`)
    detail = JSON.parse(readFileSync(join(cacheDirectory, 'detail.json'), 'utf8'))
    bytes = new Uint8Array(readFileSync(join(cacheDirectory, 'package.vsix')))
  }
  const digest = sha256(bytes)
  if (digest !== lockedDigest) {
    throw new Error(`${id} ${version} (${target}): package sha256 ${digest} does not match ${lockedDigest} in official-plugins.lock.json`)
  }
  const verified = verify(detail, bytes)
  mkdirSync(cacheDirectory, { recursive: true })
  writeFileSync(join(cacheDirectory, 'detail.json'), `${JSON.stringify(detail)}\n`)
  writeFileSync(join(cacheDirectory, 'package.vsix'), bytes)
  return { version, bytes, detail, ...verified }
}
