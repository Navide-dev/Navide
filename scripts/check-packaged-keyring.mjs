// After electron-builder: the packaged app must carry @napi-rs/keyring (the
// credential vault's system store) and this platform's prebuilt binding,
// unpacked from the asar so Electron can load it. Loads it with this
// checkout's Electron (same version as the packaged one, without the
// packaged app's fuses) straight from app.asar, and only checks that
// AsyncEntry is there: it never reads or writes the system store.
import { spawnSync } from 'node:child_process'
import { existsSync, readdirSync, statSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const repositoryRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')

/** The binding package @napi-rs/keyring loads on a platform and arch. */
export const KEYRING_BINDINGS = {
  'darwin-arm64': 'keyring-darwin-arm64',
  'darwin-x64': 'keyring-darwin-x64',
  'win32-x64': 'keyring-win32-x64-msvc',
  'win32-arm64': 'keyring-win32-arm64-msvc',
  'linux-x64': 'keyring-linux-x64-gnu',
  'linux-arm64': 'keyring-linux-arm64-gnu',
}

/** Every app.asar under `dir`, at most `depth` levels down. */
export function findAsars(dir, depth = 4) {
  if (!existsSync(dir)) return []
  const found = []
  for (const name of readdirSync(dir)) {
    const path = join(dir, name)
    if (name === 'app.asar' && statSync(path).isFile()) found.push(path)
    else if (depth > 0 && statSync(path).isDirectory() && !name.endsWith('.asar.unpacked')) found.push(...findAsars(path, depth - 1))
  }
  return found
}

function main() {
  const target = `${process.platform}-${process.arch}`
  const binding = KEYRING_BINDINGS[target]
  if (!binding) throw new Error(`No @napi-rs/keyring binding is expected for ${target}.`)
  const output = resolve(repositoryRoot, process.argv[2] ?? 'dist-release')
  const asars = findAsars(output)
  if (asars.length !== 1) throw new Error(`Expected one packaged app.asar under ${output}, found ${asars.length}: ${asars.join(', ')}`)
  const asar = asars[0]
  const unpacked = join(`${asar}.unpacked`, 'node_modules', '@napi-rs', binding)
  const nodes = existsSync(unpacked) ? readdirSync(unpacked).filter(name => name.endsWith('.node')) : []
  if (nodes.length === 0) throw new Error(`The packaged app has no ${binding} .node in ${unpacked}.`)
  const electron = createRequire(import.meta.url)('electron')
  const probe = 'const m = require(process.argv[1]); if (typeof m.AsyncEntry !== "function") { console.error("AsyncEntry missing"); process.exit(3) }'
  const result = spawnSync(electron, ['-e', probe, join(asar, 'node_modules', '@napi-rs', 'keyring')], {
    env: { ...process.env, ELECTRON_RUN_AS_NODE: '1' },
    encoding: 'utf8',
    timeout: 60_000,
  })
  if (result.status !== 0) {
    throw new Error(`Loading @napi-rs/keyring from ${asar} failed (${result.status ?? result.signal ?? result.error?.message}): ${result.stderr}`)
  }
  console.log(`@napi-rs/keyring loads from ${asar} (${binding}/${nodes.join(', ')}).`)
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main()
