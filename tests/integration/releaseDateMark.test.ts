import { afterEach, describe, expect, it } from 'vitest'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { parse } from 'yaml'

const script = resolve('scripts/verify-release-version.mjs')
const roots: string[] = []
afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true })
})

/** Runs the check in a repository of version 1.2.3 that tracks `files`; without `git`, in a plain folder. */
function check(files: Record<string, string>, tag?: string, untracked: Record<string, string> = {}, git = true) {
  const root = mkdtempSync(join(tmpdir(), 'navide-release-date-'))
  roots.push(root)
  const write = (entries: Record<string, string>) => {
    for (const [path, content] of Object.entries(entries)) {
      mkdirSync(dirname(join(root, path)), { recursive: true })
      writeFileSync(join(root, path), content)
    }
  }
  write({
    'package.json': '{ "version": "1.2.3" }\n',
    'backend/pyproject.toml': 'version = "1.2.3"\n',
    'backend/agent_team_backend/__init__.py': '__version__ = "1.2.3"\n',
    'backend/uv.lock': 'name = "agent-team-backend"\nversion = "1.2.3"\n',
    ...files,
  })
  for (const args of git ? [['init', '-q'], ['add', '.']] : []) {
    const result = spawnSync('git', args, { cwd: root, encoding: 'utf8' })
    if (result.status !== 0) throw new Error(result.stderr)
  }
  write(untracked)
  // No repository above the temporary folder is searched instead.
  const env = { ...process.env, GIT_CEILING_DIRECTORIES: dirname(root) }
  return spawnSync(process.execPath, [script, ...(tag ? [tag] : [])], { cwd: root, encoding: 'utf8', env })
}

const MARK = 'TODO-RELEASE-DATE'
const waiting = { 'docs/en-US/privacy.md': `# Privacy\n\nCorrection, [${MARK}]: text.\n`, 'SECURITY.md': `[${MARK}]\n` }

describe('a release date left to fill in', () => {
  it('stops a release and names each file and line', () => {
    const result = check(waiting, 'v1.2.3')
    expect(result.status).not.toBe(0)
    expect(result.stderr).toContain('SECURITY.md:1\ndocs/en-US/privacy.md:3')
  })

  it('is only a reminder without a tag', () => {
    const result = check(waiting)
    expect(result.status).toBe(0)
    expect(result.stderr).toContain('WARNING')
    expect(result.stderr).toContain('docs/en-US/privacy.md:3')
  })

  it('counts in tracked Markdown files only', () => {
    const result = check({ 'README.md': '# Hi\n', 'src/a.ts': `// ${MARK}\n` }, 'v1.2.3', { 'notes.md': MARK })
    expect(result.status, result.stderr).toBe(0)
  })

  it('does not stop a build of a source archive, only a release', () => {
    const build = check(waiting, undefined, {}, false)
    expect(build.status, build.stderr).toBe(0)
    expect(build.stderr).toContain('WARNING: Could not search')
    const release = check(waiting, 'v1.2.3', {}, false)
    expect(release.status).not.toBe(0)
    expect(release.stderr).toContain('Could not search')
  })

  it('is looked for with a tag in release.sh and on a tag push, never in a dry run', () => {
    expect(readFileSync(resolve('release.sh'), 'utf8')).toMatch(/^pnpm release:check "\$TAG"$/m)
    const { jobs } = parse(readFileSync(resolve('.github/workflows/release.yml'), 'utf8')) as {
      jobs: Record<string, { steps?: Array<{ if?: string; run?: string }> }>
    }
    const steps = Object.values(jobs).flatMap((job) => job.steps ?? []).filter((step) => step.run?.includes('release:check'))
    expect(steps.length).toBeGreaterThan(0)
    for (const step of steps) expect(step.if).toBe("github.event_name == 'push'")
  })
})
