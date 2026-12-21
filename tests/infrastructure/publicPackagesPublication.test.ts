import { spawnSync } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { PLUGIN_INIT_COMMAND, PLUGIN_PACKAGES_VERSION } from '../../src/shared/marketplaceDeveloper'

// The three public npm packages ship together through
// scripts/publish-public-packages.sh; these are the invariants the script
// relies on, checked without building or packing anything.
const names = ['plugin-contracts', 'plugin-sdk', 'plugin-ui'] as const
type Manifest = {
  name: string; version: string; license?: string; files?: string[]; keywords?: string[]
  publishConfig?: { access?: string; provenance?: boolean }; repository?: { url?: string; directory?: string }
  peerDependencies?: Record<string, string>; dependencies?: Record<string, string>; engines?: { node?: string }
}
const manifests = Object.fromEntries(
  names.map((name) => [name, JSON.parse(readFileSync(`packages/${name}/package.json`, 'utf8')) as Manifest]),
) as Record<(typeof names)[number], Manifest>
const script = 'scripts/publish-public-packages.sh'

describe('public plugin packages', () => {
  it('share one 1.x version that their peer ranges accept', () => {
    const version = manifests['plugin-contracts'].version
    expect(version).toMatch(/^1\.\d+\.\d+$/)
    for (const name of names) expect(manifests[name].version, name).toBe(version)
    expect(manifests['plugin-sdk'].peerDependencies?.['@navide/plugin-contracts']).toMatch(/^\^1\./)
    expect(manifests['plugin-ui'].peerDependencies?.['@navide/plugin-sdk']).toMatch(/^\^1\./)
  })

  it('are installed from one GitHub Release that the App, the guides and the skill all name', () => {
    // The packages are not on npm: the App's entry card, the two guides and the
    // bundled skill install the tarballs of the same plugin-packages release.
    expect(PLUGIN_PACKAGES_VERSION).toBe(manifests['plugin-sdk'].version)
    const release = `https://github.com/Navide-dev/Navide/releases/download/plugin-packages-${PLUGIN_PACKAGES_VERSION}`
    expect(PLUGIN_INIT_COMMAND).toBe(
      `npx --yes --package ${release}/navide-plugin-contracts-${PLUGIN_PACKAGES_VERSION}.tgz ` +
        `--package ${release}/navide-plugin-sdk-${PLUGIN_PACKAGES_VERSION}.tgz navide-plugin init acme-hello --id acme.hello`,
    )
    for (const path of [
      'docs/en-US/build-for-navide.md',
      'docs/en-US/marketplace-publishing.md',
      'backend/agent_team_backend/bundled_skills/plugin-authoring/SKILL.md',
    ]) {
      const text = readFileSync(path, 'utf8')
      expect(text, path).toContain(`R=${release}`)
      expect(text, path).toContain(`$R/navide-plugin-sdk-${PLUGIN_PACKAGES_VERSION}.tgz`)
      // Older npm releases are named only for the Python SDK wheel, which stays on its own release.
      for (const match of text.matchAll(/navide-plugin-(?:contracts|sdk|ui)-(\d+\.\d+\.\d+)\.tgz/g)) {
        expect(match[1], path).toBe(PLUGIN_PACKAGES_VERSION)
      }
    }
  })

  it('name the current tarballs in every file the stage script checks', () => {
    // Nothing rewrites these addresses on a version bump, so the stage script
    // refuses a release while any of them names another version.
    const stage = readFileSync('scripts/stage-plugin-packages-release.sh', 'utf8')
    for (const path of [
      'docs/en-US/build-for-navide.md',
      'docs/en-US/marketplace-publishing.md',
      'docs/en-US/plugin-development-v2.md',
      'backend/agent_team_backend/bundled_skills/plugin-authoring/SKILL.md',
      'examples/hello-plugin/package.json',
      'examples/third-party-files/package.json',
      'packages/plugin-contracts/README.md',
      'packages/plugin-ui/README.md',
    ]) {
      expect(stage, path).toContain(`  ${path}\n`)
      const versions = [...readFileSync(path, 'utf8').matchAll(/navide-plugin-(?:contracts|sdk|ui)-(\d+\.\d+\.\d+)\.tgz/g)]
      expect(versions.length, path).toBeGreaterThan(0)
      for (const match of versions) expect(match[1], path).toBe(PLUGIN_PACKAGES_VERSION)
    }
  })

  it('list one SHA-256 per npm tarball in the guide, which the stage script compares with the staged bytes', () => {
    // Only packing proves a sum right, so scripts/stage-plugin-packages-release.sh
    // refuses a guide whose sums differ from the tarballs it staged. This test
    // keeps the block it compares with in the shape that check reads.
    const guide = readFileSync('docs/en-US/build-for-navide.md', 'utf8')
    const listed = [...guide.matchAll(/^[0-9a-f]{64} {2}(navide-plugin-(?:contracts|sdk|ui)-\d+\.\d+\.\d+\.tgz)$/gm)].map(
      (m) => m[1],
    )
    expect(listed.sort()).toEqual(
      ['contracts', 'sdk', 'ui'].map((name) => `navide-plugin-${name}-${PLUGIN_PACKAGES_VERSION}.tgz`),
    )
    expect(readFileSync('scripts/stage-plugin-packages-release.sh', 'utf8')).toContain('GUIDE=docs/en-US/build-for-navide.md')
  })

  it('carry the publication metadata npm shows and ship only dist (and the CLI)', () => {
    for (const name of names) {
      const manifest = manifests[name]
      expect(manifest.name).toBe(`@navide/${name}`)
      expect(manifest.license).toBe('MIT')
      expect(manifest.publishConfig?.access).toBe('public')
      expect(manifest.publishConfig?.provenance).toBe(true)
      expect(manifest.repository?.url).toBe('git+https://github.com/Navide-dev/Navide.git')
      expect(manifest.repository?.directory).toBe(`packages/${name}`)
      expect(manifest.keywords).toContain('navide')
      expect(manifest.engines?.node).toBe('>=20')
      expect(manifest.files).toContain('dist')
      expect(manifest.files).not.toContain('src')
      for (const [dependency, range] of Object.entries({ ...manifest.dependencies, ...manifest.peerDependencies })) {
        expect(range, `${name} -> ${dependency}`).not.toMatch(/^(workspace|link):/)
      }
    }
    expect(manifests['plugin-sdk'].files).toContain('bin')
    expect(manifests['plugin-sdk'].files).toContain('!bin/**/*.test.ts')
  })

  it('are published by an executable script that dry-runs by default and never takes a token', () => {
    // The index records the executable bit on every platform; Windows' file mode does not.
    expect(spawnSync('git', ['ls-files', '-s', script], { encoding: 'utf8' }).stdout).toMatch(/^100755 /)
    const source = readFileSync(script, 'utf8')
    expect(spawnSync('bash', ['-n', script]).status).toBe(0)
    expect(source).toContain('--dry-run')
    expect(source).toContain('npm whoami')
    expect(source).toContain('--publish')
    expect(source).not.toMatch(/--token|NPM_TOKEN|_authToken/)
    for (const name of names) expect(source).toContain(name)
    expect(readFileSync('docs/en-US/releases.md', 'utf8')).toContain(script)
    // publishConfig.provenance needs a CI runner; the local path opts out.
    expect(source).toContain('--provenance=false')
    expect(source).toContain('test-fixtures')
    // Spawns git and bash, which can take over 5s on a loaded Windows runner.
  }, 30_000)

  it('publish the Python plugin SDK at its API_VERSION, from a token-free script and an inactive draft', () => {
    const pyproject = readFileSync('packages/plugin-sdk-python/pyproject.toml', 'utf8')
    const apiVersion = /^API_VERSION = "([^"]+)"$/m.exec(readFileSync('backend/navide_plugin_sdk/__init__.py', 'utf8'))?.[1]
    expect(apiVersion).toMatch(/^1\.\d+\.\d+$/)
    expect(/^version = "([^"]+)"$/m.exec(pyproject)?.[1]).toBe(apiVersion)
    expect(pyproject).toContain('name = "navide-plugin-sdk"')
    expect(pyproject).toContain('dependencies = []')
    expect(pyproject).toContain('packages = ["navide_plugin_sdk"]')

    const pythonScript = 'scripts/publish-python-plugin-sdk.sh'
    expect(spawnSync('git', ['ls-files', '-s', pythonScript], { encoding: 'utf8' }).stdout).toMatch(/^100755 /)
    expect(spawnSync('bash', ['-n', pythonScript]).status).toBe(0)
    const scriptSource = readFileSync(pythonScript, 'utf8')
    expect(scriptSource).toContain('--publish')
    expect(scriptSource).toContain("git ls-files 'backend/navide_plugin_sdk/*.py'")
    expect(scriptSource).not.toMatch(/--token|PYPI_TOKEN|UV_PUBLISH_TOKEN|password/i)

    const draft = '.github/workflow-drafts/publish-python-plugin-sdk.yml'
    const workflow = readFileSync(draft, 'utf8')
    expect(existsSync('.github/workflows/publish-python-plugin-sdk.yml')).toBe(false)
    expect(workflow).toContain('id-token: write')
    expect(workflow).toContain('--trusted-publishing always')
    expect(workflow).toContain("'python-plugin-sdk-v1.*'")
    expect(workflow).not.toMatch(/secrets\.|PYPI_TOKEN|UV_PUBLISH_TOKEN|password/i)
    expect(readFileSync('docs/en-US/plugin-development-v2.md', 'utf8')).toContain(draft)
  })

  it('keep the provenance publishing workflow as an inactive, token-free draft', () => {
    const draft = '.github/workflow-drafts/publish-public-packages.yml'
    const source = readFileSync(draft, 'utf8')
    expect(existsSync('.github/workflows/publish-public-packages.yml')).toBe(false)
    expect(source).toContain('id-token: write')
    expect(source).toContain('--provenance')
    expect(source).toContain("'plugin-packages-v1.*'")
    expect(source).toContain('scripts/verify-public-packages-external.mjs')
    expect(source).not.toMatch(/secrets\.|NPM_TOKEN|NODE_AUTH_TOKEN|_authToken/)
    expect(readFileSync('docs/en-US/plugin-development-v2.md', 'utf8')).toContain(draft)
  })
})
