// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// A folder opened for the first time has no project yet: project.peek answers
// with a payload whose `project` is absent. The workspace check only reached
// _loadRunGroups — the one place that claimed runGroupsOwner — inside its
// `if (resp?.project)` branch, so on a first open the owner stayed '' for the
// life of the window. Every later _saveRunGroups was then refused with
// runGroups.ownerMismatch ("loaded for (none)"): a tab added with "+" never
// reached project.json, vanished on restart, and cli_open_agent refused it.
//
// Source-scanned, like the other App.*.test.ts files: App.vue cannot be mounted.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function body(name: string): string {
  const pat = `async function ${name}(`
  const at = appSource.indexOf(pat)
  if (at < 0) throw new Error(`${name} not found`)
  const rest = appSource.slice(at + pat.length)
  const next = /\n(?:async )?function \w+|\nconst \w+ =|\n\/\*\*/.exec(rest)
  return appSource.slice(at, at + pat.length + (next ? next.index : 4000))
}

describe('a workspace opened before it has a project can save its run groups', () => {
  const check = body('onWorkspaceCheck')
  const claim = "if (resp && !resp.project) runGroupsOwner.value = path"

  it('claims the owner when peek answers that no project exists', () => {
    expect(check).toContain(claim)
  })

  it('claims it only after currentWorkspace names the path, with no await between', () => {
    const setAt = check.indexOf('currentWorkspace.value = path')
    const claimAt = check.indexOf(claim)
    expect(setAt).toBeGreaterThan(-1)
    expect(claimAt).toBeGreaterThan(setAt)
    expect(check.slice(setAt, claimAt).replace(/\/\/.*$/gm, '')).not.toContain('await')
  })

  it('does not claim it on a failed read, where a project may still exist on disk', () => {
    // resp === null is a comm failure, not an empty workspace: claiming there
    // would let the window's empty list overwrite the real one.
    expect(check).not.toContain('if (!resp?.project) runGroupsOwner.value')
    expect(check).not.toContain('if (!resp) runGroupsOwner.value')
  })
})
