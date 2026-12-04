#!/usr/bin/env node
// Build the VM acceptance probe packages.
//
//   node tests/vm-plugins/build.mjs [--target linux-arm64,win32-arm64,darwin-arm64] [--out <dir>] [--engines <range>]
//
// --engines rewrites engines.navide in the staged copies only (packages/ is
// untouched), for a dry-run build that still carries the previous version
// (0.2.53 round: the build said 0.2.52 and every probe asked for >=0.2.53).
// The override is written into build-report.json.
//
// For each target: cross-compiles the shared Go backend (tests/vm-plugins/probe,
// standard library only, CGO off), stages every package under packages/ with
// the shared view, and packages it with this checkout's navide-plugin CLI.
// A package the CLI refuses (typically a manifest field from a 0.2.53 branch
// that is not merged into this checkout yet) is recorded as pending in
// <out>/<target>/build-report.json; the driver reports its items as PENDING.
// Nothing is signed: the driver installs through plugins_install_file_fill.
// A backend package can only be packaged on its own platform, so other
// targets are staged (stage/<name>/) and packaged in the guest.
import { spawnSync } from 'node:child_process'
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const repo = resolve(here, '../..')
const args = process.argv.slice(2)
const opt = (name, fallback) => {
  const at = args.indexOf(name)
  return at >= 0 ? args[at + 1] : fallback
}
const targets = opt('--target', 'linux-arm64,win32-arm64,darwin-arm64').split(',')
const outRoot = resolve(opt('--out', join(here, 'dist')))
const engines = opt('--engines', '')
const cli = join(repo, 'packages/plugin-sdk/bin/navide-plugin.mjs')
const GO = { linux: 'linux', win32: 'windows', darwin: 'darwin' }

function run(cmd, argv, env = {}) {
  const r = spawnSync(cmd, argv, { encoding: 'utf8', env: { ...process.env, ...env } })
  return { ok: r.status === 0, out: `${r.stdout ?? ''}${r.stderr ?? ''}`.trim() }
}

const packages = readdirSync(join(here, 'packages')).filter((n) => existsSync(join(here, 'packages', n, 'manifest.json'))).sort()
const host = `${process.platform}-${process.arch}`

// Cross-compile the backend for one target and stage every package folder.
function stageTarget(target, dir) {
  const [platform, arch] = target.split('-')
  if (!GO[platform]) throw new Error(`unknown target ${target}`)
  mkdirSync(dir, { recursive: true })
  const exe = platform === 'win32' ? 'probe.exe' : 'probe'
  const binary = join(dir, `bin-${exe}`)
  const go = run('go', ['-C', join(here, 'probe'), 'build', '-trimpath', '-ldflags=-s -w', '-o', binary, '.'], {
    GOOS: GO[platform], GOARCH: arch === 'x64' ? 'amd64' : arch, CGO_ENABLED: '0',
  })
  if (!go.ok) throw new Error(`go build ${target} failed:\n${go.out}`)
  const stages = {}
  for (const name of packages) {
    const stage = join(dir, 'stage', name)
    mkdirSync(join(stage, 'frontend/main'), { recursive: true })
    mkdirSync(join(stage, 'backend'), { recursive: true })
    cpSync(join(here, 'packages', name, 'manifest.json'), join(stage, 'manifest.json'))
    cpSync(join(here, 'view/index.html'), join(stage, 'frontend/main/index.html'))
    cpSync(join(here, 'view/main.js'), join(stage, 'frontend/main/main.js'))
    cpSync(binary, join(stage, 'backend', exe))
    const manifest = JSON.parse(readFileSync(join(stage, 'manifest.json'), 'utf8'))
    if (engines) {
      manifest.engines = { ...manifest.engines, navide: engines }
      writeFileSync(join(stage, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`)
    }
    writeFileSync(join(stage, 'README.md'), `# ${manifest.name}\n\n${manifest.marketplace.description}\nTest package for the Navide VM acceptance run; never published.\n`)
    const files = ['manifest.json', 'README.md', 'frontend/main/index.html', 'frontend/main/main.js', `backend/${exe}`]
    writeFileSync(join(stage, 'artifact-files.json'), `${JSON.stringify({ files }, null, 2)}\n`)
    stages[name] = { stage, id: manifest.id, version: manifest.version }
  }
  return stages
}

// navide-plugin validates and packages a backend only for the machine it runs
// on, so every manifest is validated once against a host build; folders for
// other targets are staged and packaged in the guest (MCP plugins_package,
// scripts/vm-retest/guest/plugin_accept.py).
const hostStages = stageTarget(host, join(outRoot, `_validate-${host}`))
const verdict = {}
for (const [name, s] of Object.entries(hostStages)) {
  const check = run(process.execPath, [cli, 'validate', s.stage, '--target', host])
  verdict[name] = check.ok ? { ok: true } : { ok: false, error: check.out.slice(-1200) }
}

for (const target of targets) {
  const dir = join(outRoot, target)
  const stages = stageTarget(target, dir)
  const report = { target, builtAt: new Date().toISOString(), ...(engines ? { enginesOverride: engines } : {}), packages: {} }
  for (const [name, s] of Object.entries(stages)) {
    let r
    if (!verdict[name].ok) {
      r = { ok: false, id: s.id, pending: true, stage: s.stage, error: verdict[name].error }
    } else if (target === host) {
      const vsix = join(dir, `${s.id}-${s.version}-${target}.vsix`)
      rmSync(vsix, { force: true }) // the CLI never replaces an existing file
      const pkg = run(process.execPath, [cli, 'package', s.stage, '--target', target, '--out', vsix])
      r = pkg.ok ? { ok: true, id: s.id, stage: s.stage, file: vsix } : { ok: false, id: s.id, stage: s.stage, error: pkg.out.slice(-1200) }
    } else {
      r = { ok: true, id: s.id, stage: s.stage, packOnGuest: true }
    }
    report.packages[name] = r
    console.log(`${target} ${name}: ${r.pending ? 'PENDING (manifest refused by this checkout)' : r.file ? 'packaged' : r.ok ? 'staged (package in the guest)' : 'FAILED'}`)
  }
  writeFileSync(join(dir, 'build-report.json'), `${JSON.stringify(report, null, 2)}\n`)
}
