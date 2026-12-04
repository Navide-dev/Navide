// Build the Windows sandbox helper for third-party plugin backends:
// build/sandbox/navide-sandbox.exe.
//
// Windows only: electron-builder packages build/sandbox/ into <resources>/bin/
// on Windows, and main spawns it to run each third-party backend inside an
// AppContainer and a Job Object (see native/navide-sandbox/ and
// src/main/plugins/pluginBackendSandboxWindows.ts). Elsewhere this script does
// nothing. Without the helper third-party backends stay unavailable on
// Windows (there is no unsandboxed fallback), so by default a missing cargo or
// a broken build warns and exits 0. Set NAVIDE_SANDBOX_REQUIRED=1 to make any
// failure fatal (release jobs that must ship it).

import { spawnSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

if (process.platform !== 'win32') {
  console.log('[sandbox] not Windows; skipping')
  process.exit(0)
}

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const crate = join(root, 'native', 'navide-sandbox')
const outDir = join(root, 'build', 'sandbox')
const required = process.env.NAVIDE_SANDBOX_REQUIRED === '1'

function giveUp(message) {
  if (required) {
    console.error(`[sandbox] ${message} (NAVIDE_SANDBOX_REQUIRED=1)`)
    process.exit(1)
  }
  console.warn(`[sandbox] WARNING: ${message}; third-party plugin backends stay unavailable in this build`)
  process.exit(0)
}

mkdirSync(outDir, { recursive: true })

const probe = spawnSync('cargo', ['--version'], { stdio: 'ignore' })
if (probe.error || probe.status !== 0) giveUp('cargo not found')

const build = spawnSync('cargo', ['build', '--release', '--locked', '--manifest-path', join(crate, 'Cargo.toml')], {
  stdio: 'inherit',
})
if (build.error || build.status !== 0) giveUp('cargo build failed')

const binary = join(crate, 'target', 'release', 'navide-sandbox.exe')
if (!existsSync(binary)) giveUp(`${binary} missing after the build`)
copyFileSync(binary, join(outDir, 'navide-sandbox.exe'))
console.log(`[sandbox] built ${join(outDir, 'navide-sandbox.exe')}`)
