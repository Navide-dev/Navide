import { afterEach, describe, expect, it } from 'vitest'
import { createHash } from 'node:crypto'
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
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

const sha512 = (text: string): string => createHash('sha512').update(text).digest('base64')

/**
 * --execute against fakes: `gh release download` writes `files`, `aws` copies
 * into a local site folder (honouring --exclude/--include in order) and logs
 * each call, `curl` serves that folder. openssl and shasum are the real ones.
 */
function execute(
  files: Record<string, string>,
  alreadyServed: string[] = [],
  overrides: Record<string, { sha512: string; size: number }> = {},
) {
  const root = mkdtempSync(join(tmpdir(), 'navide-backfill-exec-'))
  roots.push(root)
  const log = join(root, 'calls.log')
  const site = join(root, 'site')
  const fixture = join(root, 'fixture')
  mkdirSync(join(site, 'v0.2.1'), { recursive: true })
  mkdirSync(fixture)
  for (const [name, body] of Object.entries(files)) writeFileSync(join(fixture, name), body)
  for (const name of alreadyServed) writeFileSync(join(site, 'v0.2.1', name), files[name] ?? 'x')
  const assets = Object.entries(files).map(([name, body]) => `${name}\t${Buffer.byteLength(body)}`).join('\n')
  writeFileSync(join(root, 'rows.jsonl'), JSON.stringify(['v0.2.1', assets]) + '\n')
  writeFileSync(join(root, 'gh'), `#!/usr/bin/env bash
echo "gh $*" >> "${log}"
if [ "$1" = api ]; then cat "${root}/rows.jsonl"; exit 0; fi
if [ "$1" = release ] && [ "$2" = download ]; then
  while [ "$#" -gt 0 ]; do [ "$1" = --dir ] && dir="$2"; shift; done
  mkdir -p "$dir" && cp "${fixture}"/* "$dir"/; exit 0
fi
exit 1
`)
  writeFileSync(join(root, 'aws'), `#!/usr/bin/env bash
echo "aws $*" >> "${log}"
dest="${site}/\${4#s3://navide-releases/releases/}"
if [ "$2" = cp ]; then mkdir -p "$(dirname "$dest")"; cp "$3" "$dest"; exit 0; fi
src="$3"; shift 4; filters=()
while [ "$#" -gt 0 ]; do case "$1" in --exclude|--include) filters+=("$1" "$2"); shift 2 ;; *) shift ;; esac; done
mkdir -p "$dest"
for f in "$src"/*; do
  n="$(basename "$f")"; keep=1; i=0
  while [ "$i" -lt "\${#filters[@]}" ]; do
    # shellcheck disable=SC2053
    if [[ "$n" == \${filters[$((i + 1))]} ]]; then [ "\${filters[$i]}" = --include ] && keep=1 || keep=0; fi
    i=$((i + 2))
  done
  [ "$keep" = 1 ] && cp "$f" "$dest/$n"
done
exit 0
`)
  writeFileSync(join(root, 'curl'), `#!/usr/bin/env bash
url="\${@: -1}"; path="${site}/\${url#https://dl.navide.dev/releases/}"
[ -f "$path" ] || exit 22
case " $* " in *" -o "*) while [ "$#" -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done; cp "$path" "$out" ;; esac
exit 0
`)
  for (const tool of ['gh', 'aws', 'curl']) chmodSync(join(root, tool), 0o755)
  writeFileSync(join(root, 'overrides.json'), JSON.stringify(overrides))
  const result = spawnSync('bash', [script, '--from', 'v0.2.1', '--to', 'v0.2.1', '--execute'], {
    cwd: root,
    encoding: 'utf8',
    env: { ...process.env, PATH: `${root}:${process.env.PATH}`, TMPDIR: root, RELEASE_DMG_OVERRIDES: join(root, 'overrides.json') },
  })
  const calls = existsSync(log) ? readFileSync(log, 'utf8').trim().split('\n') : []
  return { status: result.status, stdout: result.stdout, stderr: result.stderr, aws: calls.filter((c) => c.startsWith('aws ')), site }
}

function release(manifestFiles = ['Navide-0.2.1-arm64.zip', 'Navide-0.2.1-arm64.dmg'], dmgRepeatsZip = false) {
  const files: Record<string, string> = {
    'Navide-0.2.1-arm64.zip': 'zip-bytes',
    'Navide-0.2.1-arm64.dmg': 'dmg-bytes',
    'Navide-0.2.1-arm64.zip.blockmap': 'map',
  }
  // v0.1.65-v0.1.75: the DMG entry carries the ZIP's sha512 and size.
  const source = (name: string): string => (dmgRepeatsZip && name.endsWith('.dmg') ? files['Navide-0.2.1-arm64.zip'] : files[name])
  const entries = manifestFiles.map((name) => `  - url: ${name}\n    sha512: ${sha512(source(name))}\n    size: ${source(name).length}\n`)
  files['latest-mac.yml'] = `version: 0.2.1\nfiles:\n${entries.join('')}path: Navide-0.2.1-arm64.zip\n`
  return files
}

describe.skipIf(isWindows())('backfill release mirror --execute', () => {
  it('copies, verifies, and writes SHA256SUMS last as the completion mark', () => {
    const { status, stdout, aws, site } = execute(release())
    expect(status).toBe(0)
    expect(stdout).toContain('v0.2.1: mirrored and verified')
    expect(aws.at(-1)).toMatch(/^aws s3 cp .*SHA256SUMS s3:\/\/navide-releases\/releases\/v0.2.1\/SHA256SUMS/)
    const binaries = aws.findIndex((c) => c.includes("--exclude *.yml"))
    const manifests = aws.findIndex((c) => c.includes('--include *.yml'))
    expect(binaries).toBeGreaterThan(-1)
    expect(manifests).toBeGreaterThan(binaries)
    expect(existsSync(join(site, 'v0.2.1', 'SHA256SUMS'))).toBe(true)
  })

  it('redoes a release a failed run left half uploaded', () => {
    const { status, stdout } = execute(release(), ['latest-mac.yml', 'Navide-0.2.1-arm64.zip'])
    expect(status).toBe(0)
    expect(stdout).not.toContain('already on the mirror')
    expect(stdout).toContain('v0.2.1: mirrored and verified')
  })

  it('skips a release whose SHA256SUMS is already served', () => {
    const { status, stdout, aws } = execute(release(), ['SHA256SUMS'])
    expect(status).toBe(0)
    expect(stdout).toContain('v0.2.1: already on the mirror, skipped')
    expect(aws).toEqual([])
  })

  it('stops before uploading when no installer could be verified', () => {
    const { status, stderr, aws } = execute(release([]))
    expect(status).toBe(1)
    expect(stderr).toContain('no installer in latest-mac.yml')
    expect(aws).toEqual([])
  })

  it('checks a DMG the manifest got wrong against the overrides', () => {
    const files = release(undefined, true)
    const { status, stdout, aws } = execute(files, [], { '0.2.1': { sha512: sha512('dmg-bytes'), size: 9 } })
    expect(status).toBe(0)
    expect(stdout).toContain('Navide-0.2.1-arm64.dmg checked against release-dmg-overrides.json')
    expect(stdout).toContain('v0.2.1: mirrored and verified')
    expect(aws.at(-1)).toMatch(/SHA256SUMS$|SHA256SUMS /)
  })

  it('stops when the manifest got the DMG wrong and the overrides lack the version', () => {
    const { status, stderr, aws } = execute(release(undefined, true))
    expect(status).toBe(1)
    expect(stderr).toContain("repeats the zip's sha512 in latest-mac.yml and has no entry in release-dmg-overrides.json")
    expect(aws).toEqual([])
  })

  it('stops when the overrides disagree with the DMG', () => {
    const { status, stderr, aws } = execute(release(undefined, true), [], { '0.2.1': { sha512: sha512('other'), size: 9 } })
    expect(status).toBe(1)
    expect(stderr).toContain('Navide-0.2.1-arm64.dmg does not match its expected sha512')
    expect(aws).toEqual([])
  })

  it('stops before uploading on a sha512 mismatch', () => {
    const files = release()
    files['Navide-0.2.1-arm64.dmg'] = 'tampered'
    const { status, stderr, aws } = execute(files)
    expect(status).toBe(1)
    expect(stderr).toContain('does not match its expected sha512')
    expect(aws).toEqual([])
  })
})
