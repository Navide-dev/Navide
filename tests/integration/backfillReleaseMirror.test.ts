import { afterEach, describe, expect, it } from 'vitest'
import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { isWindows } from '../../src/shared/osplat'

const script = resolve('scripts/backfill-release-mirror.sh')
const roots: string[] = []
afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true })
})

// The rows `gh api ... --jq` would print: [tag, "name\tsize\n..."].
const ROWS = [
  ['v0.2.2', 'Navide-0.2.2-arm64.zip\t500\nNavide-0.2.2-win-x64.exe\t600'],
  ['v0.2.1', 'latest-mac.yml\t5\nNavide-0.2.1-arm64.zip\t100\nNavide-0.2.1-arm64.dmg\t200'],
  ['v0.1.40', 'latest-mac.yml\t5\nNavide-0.1.40-arm64.dmg\t300'],
]

function run(args: string[]): { status: number | null; stdout: string; calls: string } {
  const root = mkdtempSync(join(tmpdir(), 'navide-backfill-'))
  roots.push(root)
  const log = join(root, 'calls.log')
  writeFileSync(join(root, 'rows.jsonl'), ROWS.map((row) => JSON.stringify(row)).join('\n') + '\n')
  writeFileSync(join(root, 'gh'), `#!/usr/bin/env bash
echo "gh $*" >> "${log}"
if [ "$1" = api ]; then cat "${root}/rows.jsonl"; exit 0; fi
exit 1
`)
  // Anything that would download or upload is recorded and fails.
  for (const tool of ['aws', 'curl', 'openssl']) {
    writeFileSync(join(root, tool), `#!/usr/bin/env bash\necho "${tool} $*" >> "${log}"\nexit 1\n`)
  }
  for (const tool of ['gh', 'aws', 'curl', 'openssl']) chmodSync(join(root, tool), 0o755)
  const result = spawnSync('bash', [script, ...args], {
    cwd: root,
    encoding: 'utf8',
    env: { ...process.env, PATH: `${root}:${process.env.PATH}` },
  })
  return { status: result.status, stdout: result.stdout, calls: existsSync(log) ? readFileSync(log, 'utf8') : '' }
}

describe.skipIf(isWindows())('backfill release mirror', () => {
  it('only lists by default: no download, no upload', () => {
    const { status, stdout, calls } = run([])
    expect(status).toBe(0)
    expect(stdout).toContain('DRY RUN')
    expect(stdout).toContain('Navide-0.2.1-arm64.dmg')
    expect(stdout).toContain('Navide-0.1.40-arm64.dmg')
    expect(stdout).not.toContain('0.2.2')
    expect(stdout).toContain('2 releases, 5 files, 610 bytes')
    expect(calls.trim().split('\n')).toEqual([expect.stringMatching(/^gh api /)])
  })

  it('honours --from and --to and refuses a bad tag', () => {
    expect(run(['--from', 'v0.2.0']).stdout).toContain('1 releases, 3 files, 305 bytes')
    expect(run(['--to', '0.2.1']).status).toBe(2)
  })
})
