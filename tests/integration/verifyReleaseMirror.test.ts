import { afterEach, describe, expect, it } from 'vitest'
import { createHash } from 'node:crypto'
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { isWindows } from '../../src/shared/osplat'

const script = resolve('scripts/verify-release-mirror.sh')
const roots: string[] = []
afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true })
})

const sha256 = (text: string): string => createHash('sha256').update(text).digest('hex')

/**
 * A GitHub release with `github` assets and a mirror serving `served` files
 * under releases/v0.2.55/, plus the SHA256SUMS the mirror job writes for the
 * installers only.
 */
function run(github: Record<string, string>, served: Record<string, string>, sums: string[]) {
  const root = mkdtempSync(join(tmpdir(), 'navide-verify-mirror-'))
  roots.push(root)
  const site = join(root, 'site')
  mkdirSync(join(site, 'v0.2.55'), { recursive: true })
  mkdirSync(join(site, 'latest'), { recursive: true })
  for (const [name, body] of Object.entries(served)) writeFileSync(join(site, 'v0.2.55', name), body)
  writeFileSync(join(site, 'v0.2.55', 'SHA256SUMS'), sums.map((n) => `${sha256(served[n])}  ${n}\n`).join(''))
  writeFileSync(join(site, 'latest', 'latest-mac.yml'), 'version: 0.2.55\n')
  const rows = Object.entries(github).map(([name, body]) => `${name}\t${sha256(body)}\t${Buffer.byteLength(body)}`)
  writeFileSync(join(root, 'rows.txt'), rows.join('\n') + '\n')
  writeFileSync(join(root, 'gh'), `#!/usr/bin/env bash\ncat "${root}/rows.txt"\n`)
  // curl: -fsSL <url> prints the file; -sI <url> prints headers.
  writeFileSync(join(root, 'curl'), `#!/usr/bin/env bash
url="\${@: -1}"
path="${site}/\${url#https://dl.navide.dev/releases/}"
if [ "$1" = "-sI" ]; then
  if [ -f "$path" ]; then printf 'HTTP/2 200\\r\\ncontent-length: %s\\r\\n\\r\\n' "$(wc -c < "$path" | tr -d ' ')"; else printf 'HTTP/2 404\\r\\n\\r\\n'; fi
  exit 0
fi
[ -f "$path" ] || exit 22
cat "$path"
`)
  chmodSync(join(root, 'gh'), 0o755)
  chmodSync(join(root, 'curl'), 0o755)
  const result = spawnSync('bash', [script, 'v0.2.55'], {
    cwd: root,
    encoding: 'utf8',
    env: { ...process.env, PATH: `${root}:${process.env.PATH}` },
  })
  return { status: result.status, stdout: result.stdout }
}

describe.skipIf(isWindows())('verify release mirror', () => {
  const installers = { 'latest-mac.yml': 'version: 0.2.55\n', 'Navide-0.2.55-arm64.zip': 'zip' }

  it('checks the catalog against its own mirror copy, not SHA256SUMS', () => {
    const catalog = '{"schemaVersion":1}\n'
    const files = { ...installers, 'release-catalog.json': catalog }
    const { status, stdout } = run(files, files, Object.keys(installers))
    expect(stdout).not.toContain('FAIL')
    expect(stdout).toContain('ok    release-catalog.json')
    expect(status).toBe(0)
  })

  it('fails when the mirror copy of the catalog differs from GitHub', () => {
    const files = { ...installers, 'release-catalog.json': '{"schemaVersion":1}\n' }
    const { status, stdout } = run(files, { ...files, 'release-catalog.json': '{}\n' }, Object.keys(installers))
    expect(stdout).toContain('FAIL  release-catalog.json')
    expect(status).toBe(1)
  })

  it('says so when the mirror has no copy of the catalog', () => {
    const files = { ...installers, 'release-catalog.json': '{"schemaVersion":1}\n' }
    const { status, stdout } = run(files, installers, Object.keys(installers))
    expect(stdout).toContain('FAIL  could not fetch release-catalog.json from the mirror')
    expect(stdout).not.toContain('release-catalog.json  missing from mirror SHA256SUMS')
    expect(status).toBe(1)
  })

  it('still fails an installer missing from SHA256SUMS', () => {
    const { status, stdout } = run(installers, installers, ['latest-mac.yml'])
    expect(stdout).toContain('FAIL  Navide-0.2.55-arm64.zip  missing from mirror SHA256SUMS')
    expect(status).toBe(1)
  })
})
