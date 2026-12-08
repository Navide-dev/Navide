import { describe, expect, it } from 'vitest'
import { spawnSync } from 'node:child_process'
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { parse } from 'yaml'
import { isWindows } from '../../src/shared/osplat'

describe('mirror workflow', () => {
  const workflow = parse(readFileSync('.github/workflows/mirror.yml', 'utf8'))
  const steps = workflow.jobs.mirror.steps as Array<{ name?: string }>
  const indexOf = (name: string): number => steps.findIndex((step) => step.name === name)

  it('verifies the mirrored bytes before it points the updater feed at them', () => {
    // releases/latest/ is the updater's feed: swapping it before the check
    // would ship a release whose mirror failed while GitHub keeps it a draft.
    const verify = indexOf('Verify the mirror serves what GitHub serves')
    const replaceLatest = indexOf('Replace releases/latest/')
    expect(verify).toBeGreaterThan(-1)
    expect(replaceLatest).toBeGreaterThan(-1)
    expect(verify).toBeLessThan(replaceLatest)
  })

  it('keeps whats-new.json best effort: its steps never fail the mirror', () => {
    // The installers are the mirror's job; the announcements file is extra.
    // Every step that touches it continues on error, and the installer steps
    // never mention it, so a failed export, upload or check cannot fail the job.
    const whatsNew = [
      'Set up Node.js', 'Export the announcements as whats-new.json',
      'Publish whats-new.json to releases/<tag>/', 'Publish whats-new.json to releases/latest/',
      'Check the mirrored whats-new.json',
    ]
    for (const name of whatsNew) {
      const step = steps[indexOf(name)] as { 'continue-on-error'?: boolean }
      expect(step, name).toBeDefined()
      expect(step['continue-on-error'], name).toBe(true)
    }
    for (const name of ['Download the release (a draft when called by release.yml)', 'Upload to releases/<tag>/', 'Verify the mirror serves what GitHub serves', 'Replace releases/latest/']) {
      const step = steps[indexOf(name)] as { run: string; 'continue-on-error'?: boolean }
      expect(step.run, name).not.toContain('whats-new')
      expect(step['continue-on-error'], name).toBeUndefined()
    }
    // latest/ is uploaded after Replace (whose --delete removed it), only when
    // Replace ran, and never waits on the releases/<tag>/ upload or check.
    const latest = steps[indexOf('Publish whats-new.json to releases/latest/')] as { if: string; run: string }
    expect(indexOf('Publish whats-new.json to releases/latest/')).toBeGreaterThan(indexOf('Replace releases/latest/'))
    expect(latest.if).toContain("steps.replace_latest.outcome == 'success'")
    expect(latest.if).not.toContain('whats_new_publish')
    expect(latest.if).not.toContain('whats_new_check')
    expect(indexOf('Check the mirrored whats-new.json')).toBeGreaterThan(indexOf('Publish whats-new.json to releases/latest/'))
    expect(latest.run).not.toContain('cmp')
    const warn = steps[indexOf('Warn when whats-new.json was not published')] as { if: string; run: string }
    for (const id of ['whats_new_export', 'whats_new_publish', 'whats_new_latest']) expect(warn.if).toContain(id)
    expect(warn.run).toContain('::warning::')
    expect(warn.run).toContain('GITHUB_STEP_SUMMARY')
  })

  it('builds and publishes release-catalog.json best effort, after latest/ is replaced', () => {
    // The App reads the catalog to offer other versions; like whats-new.json
    // it must never fail the installers' mirror, and latest/ gets it only
    // after Replace (whose --delete removed the previous copy) has run.
    const build = steps[indexOf('Build release-catalog.json')] as { if: string; run: string; 'continue-on-error'?: boolean }
    const publish = steps[indexOf('Publish release-catalog.json')] as {
      if: string; run: string; env: Record<string, string>; 'continue-on-error'?: boolean
    }
    expect(build['continue-on-error']).toBe(true)
    expect(publish['continue-on-error']).toBe(true)
    expect(build.if).toContain("env.WHATS_NEW_ONLY != 'true'")
    expect(build.run).toContain('scripts/build-release-catalog.mjs --tag "${TAG}"')
    expect(indexOf('Build release-catalog.json')).toBeLessThan(indexOf('Upload to releases/<tag>/'))
    expect(indexOf('Publish release-catalog.json')).toBeGreaterThan(indexOf('Replace releases/latest/'))
    expect(publish.if).toContain("steps.catalog_build.outcome == 'success'")
    expect(publish.env.LATEST_REPLACED).toContain("steps.replace_latest.outcome == 'success'")
    expect(publish.run).toContain('releases/latest/release-catalog.json')
    // Only the Latest release gets a GitHub copy; a backfill of an old tag
    // must not add assets to that old release.
    const latestBlock = publish.run.slice(publish.run.indexOf('if [ "${LATEST_REPLACED}" = true ]'))
    expect(latestBlock.slice(0, latestBlock.indexOf('fi\n'))).toContain('gh release upload "${TAG}" release-catalog.json')
    // A rerun must not fold the previous run's attached catalog into the
    // installers' checksum list.
    const download = steps[indexOf('Download the release (a draft when called by release.yml)')] as { run: string }
    expect(download.run.indexOf('rm -f mirror/release-catalog.json')).toBeLessThan(download.run.indexOf('sha256sum'))
    const warn = steps[indexOf('Warn when release-catalog.json was not published')] as { if: string; run: string }
    for (const id of ['catalog_build', 'catalog_publish']) expect(warn.if).toContain(id)
    expect(warn.run).toContain('::warning::')
    expect(workflow.jobs.mirror.steps[0].with['sparse-checkout']).toContain('src/shared')
  })

  it('bounds the catalog build and keeps it out of the latest/ sync', () => {
    const build = steps[indexOf('Build release-catalog.json')] as { 'timeout-minutes'?: number }
    expect(build['timeout-minutes']).toBe(5)
    const publish = steps[indexOf('Publish release-catalog.json')] as { run: string; 'timeout-minutes'?: number }
    expect(publish['timeout-minutes']).toBe(5)
    const curls = publish.run.split('\n').filter((line) => /\bcurl\b/.test(line))
    expect(curls.length).toBeGreaterThan(0)
    for (const line of curls) expect(line).toContain('--max-time 60')
    // --delete would otherwise remove latest/'s catalog before this release's
    // is built, leaving the App with no list at all when the build fails.
    const replace = steps[indexOf('Replace releases/latest/')] as { run: string }
    const syncs = replace.run.split('aws s3 sync').slice(1)
    expect(syncs).toHaveLength(2)
    for (const sync of syncs) expect(sync.split('\n\n')[0]).toMatch(/--exclude release-catalog\.json/)
  })

  it.skipIf(isWindows())('publishes the catalog: invalidates the tag copy and runs every check', () => {
    const publish = steps[indexOf('Publish release-catalog.json')] as { run: string }
    const root = mkdtempSync(join(tmpdir(), 'navide-mirror-catalog-'))
    try {
      const log = join(root, 'calls.log')
      writeFileSync(join(root, 'step.sh'), publish.run)
      writeFileSync(join(root, 'release-catalog.json'), '{}\n')
      for (const tool of ['aws', 'gh', 'sleep']) {
        writeFileSync(join(root, tool), `#!/usr/bin/env bash\necho "${tool} $*" >> "${log}"\n`)
      }
      // The tag copy is served stale (CloudFront), latest/ serves the new one.
      writeFileSync(join(root, 'curl'), `#!/usr/bin/env bash
echo "curl $*" >> "${log}"
while [ "$#" -gt 1 ]; do [ "$1" = -o ] && out="$2"; shift; done
case "$1" in */v0.2.55/*) echo stale > "$out" ;; *) cp release-catalog.json "$out" ;; esac
`)
      for (const tool of ['aws', 'gh', 'sleep', 'curl']) chmodSync(join(root, tool), 0o755)
      const result = spawnSync('bash', ['--noprofile', '--norc', '-eo', 'pipefail', 'step.sh'], {
        cwd: root,
        encoding: 'utf8',
        env: {
          ...process.env, PATH: `${root}:${process.env.PATH}`, TAG: 'v0.2.55', MIRROR_BUCKET: 'bucket',
          MIRROR_DISTRIBUTION: 'DIST', LATEST_REPLACED: 'true', GITHUB_REPOSITORY: 'o/r', GITHUB_STEP_SUMMARY: join(root, 'summary'),
        },
      })
      const calls = readFileSync(log, 'utf8')
      expect(calls).toContain('--paths /releases/v0.2.55/release-catalog.json')
      expect(calls).toMatch(/curl .*\/releases\/latest\/release-catalog\.json/)
      // The stale tag copy is retried, then reported; latest/ is still checked.
      expect(calls.match(/curl .*\/releases\/v0\.2\.55\/release-catalog\.json/g)?.length).toBeGreaterThan(1)
      expect(result.status).toBe(1)
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('republishes only whats-new.json on a whats_new_only run', () => {
    // Adding a release's videos after it shipped must not touch the
    // installers or the updater feed, and must fail when nothing reached /news.
    expect(workflow.on.workflow_dispatch.inputs.whats_new_only.type).toBe('boolean')
    expect(workflow.jobs.mirror.env.WHATS_NEW_ONLY).toBe('${{ inputs.whats_new_only == true }}')
    for (const name of ['Download the release (a draft when called by release.yml)', 'Upload to releases/<tag>/', 'Verify the mirror serves what GitHub serves', 'Replace releases/latest/']) {
      expect((steps[indexOf(name)] as { if: string }).if, name).toContain("env.WHATS_NEW_ONLY != 'true'")
    }
    const guard = steps[indexOf('Refuse to move releases/latest/ back to an older release')] as { if: string }
    expect(guard.if).toContain("env.WHATS_NEW_ONLY == 'true'")
    const latest = steps[indexOf('Publish whats-new.json to releases/latest/')] as { if: string }
    expect(latest.if).toContain("env.WHATS_NEW_ONLY == 'true' && steps.latest_guard.outputs.is_latest == 'true'")
    const tag = steps[indexOf('Publish whats-new.json to releases/<tag>/')] as { run: string }
    expect(tag.run).toContain('--paths "/releases/${TAG}/whats-new.json"')
    const warn = steps[indexOf('Warn when whats-new.json was not published')] as { run: string }
    expect(warn.run).toContain('if [ "${WHATS_NEW_ONLY}" = true ]; then exit 1; fi')
  })
})
