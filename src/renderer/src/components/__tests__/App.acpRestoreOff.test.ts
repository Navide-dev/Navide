// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'

// Source-scanned like the other App.*.test.ts files: App.vue cannot be mounted.
// restoreWorkspacePanes is pinned to its text without this one line by
// App.tuiUnchanged.test.ts; this checks what the line itself does.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const at = appSource.indexOf('async function restoreWorkspacePanes(')
const body = appSource.slice(at, appSource.indexOf('\n}\n', at))
const hook = body.split('\n').find((l) => l.includes('acp.restore('))?.trim() ?? ''

function runHook(acpEnabled: boolean, saved: boolean) {
  const acp = { hasSaved: vi.fn(() => saved), restore: vi.fn(async () => {}) }
  const onAcpSpawn = vi.fn()
  // eslint-disable-next-line no-new-func
  new Function('acpEnabled', 'acp', 'workspacePath', 'onAcpSpawn', hook)({ value: acpEnabled }, acp, '/work', onAcpSpawn)
  return { acp, onAcpSpawn }
}

describe('bringing ACP panes back on a workspace restore', () => {
  it('is one line, last before the return, that hands nothing back and waits for nothing', () => {
    expect(body.split('\n').filter((l) => l.includes('acp.restore(') || l.includes('acpEnabled'))).toHaveLength(1)
    expect(hook.startsWith('if (acpEnabled.value && acp.hasSaved(workspacePath)) void acp.restore(')).toBe(true)
    expect(body.trimEnd().endsWith(`${hook}\n  return coldBatch`)).toBe(true)
  })

  it('with the ACP setting off, calls nothing: the restore runs exactly as before', () => {
    const { acp, onAcpSpawn } = runHook(false, true)
    expect(acp.hasSaved).not.toHaveBeenCalled()
    expect(acp.restore).not.toHaveBeenCalled()
    expect(onAcpSpawn).not.toHaveBeenCalled()
  })

  it('with the setting on, restores only when the workspace had ACP panes', () => {
    expect(runHook(true, false).acp.restore).not.toHaveBeenCalled()
    const { acp } = runHook(true, true)
    expect(acp.restore).toHaveBeenCalledWith('/work', expect.any(Function))
  })
})
