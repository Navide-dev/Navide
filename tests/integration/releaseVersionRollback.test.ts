import { afterEach, describe, expect, it } from 'vitest'
import { mkdtempSync, readFileSync, rmSync, writeFileSync, mkdirSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { isWindows } from '../../src/shared/osplat'

const releaseScript = resolve('release.sh')
const roots: string[] = []
afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true })
})

// Loads VERSION_FILES, fail(), run_gates() and the rollback trap from
// release.sh (running the script itself would start a release), rewrites
// every version file, then fails where the gate given as $2 says.
const program = `set -Eeuo pipefail
IFS=$'\\n\\t'
eval "$(sed -n -e '/^VERSION_FILES=(/,/^)/p' -e '/^fail() {/,/^}/p' -e '/^run_gates() {/,/^}/p' \\
  -e '/^rollback_version_files() {/,/^trap rollback_version_files EXIT/p' "$1")"
version_changed=true
for file in "\${VERSION_FILES[@]}"; do echo changed > "$file"; done
case "$2" in
  gate) run_gates true -- false ;;
  top) false ;;
esac`

function versionFiles(): string[] {
  const block = readFileSync(releaseScript, 'utf8').match(/^VERSION_FILES=\(\n([\s\S]*?)\n\)/m)
  if (!block) throw new Error('VERSION_FILES not found in release.sh')
  return block[1].split('\n').map((line) => line.trim()).filter(Boolean)
}

function repoWithVersionFiles(files: string[]): string {
  const root = mkdtempSync(join(tmpdir(), 'navide-release-rollback-'))
  roots.push(root)
  const git = (...args: string[]) => {
    const result = spawnSync('git', args, { cwd: root, encoding: 'utf8' })
    if (result.status !== 0) throw new Error(result.stderr)
  }
  git('init', '-q')
  for (const file of files) {
    mkdirSync(dirname(join(root, file)), { recursive: true })
    writeFileSync(join(root, file), 'original\n')
  }
  git('add', '.')
  git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-qm', 'init')
  return root
}

describe.skipIf(isWindows())('release.sh version file rollback', () => {
  it('lists more than one version file', () => {
    expect(versionFiles().length).toBeGreaterThan(1)
  })

  // 0.2.58: a gate failing inside run_gates (local IFS=' ') made the trap
  // pass all files to git restore as one pathspec.
  it.each(['gate', 'top'])('restores every version file when the release fails (%s)', (where) => {
    const files = versionFiles()
    const cwd = repoWithVersionFiles(files)
    const env = { ...process.env }
    delete env.NAVIDE_RELEASE_OVERLAP_GATES
    const result = spawnSync('bash', ['-c', program, 'test', releaseScript, where], {
      cwd, encoding: 'utf8', timeout: 30_000, env,
    })
    expect(result.status).not.toBe(0)
    expect(result.stderr).toContain('restoring version files')
    expect(result.stderr).not.toContain('pathspec')
    for (const file of files) expect(readFileSync(join(cwd, file), 'utf8'), file).toBe('original\n')
  })
})
