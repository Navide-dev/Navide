// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// #983: a pipeline pane with no slot label or stage index sent no unspawn at
// all when closed, so its PTY sweep and Codex home reclaim never ran and its
// home stayed in ~/.codex-panes. It now falls through to manual_pane.unspawn
// (the store skips pipeline records; the PTY sweep and home reclaim still run).
//
// Source-scanned, like the other App.*.test.ts files: App.vue cannot be
// mounted, since backend and terminal lifecycles start on mount.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function onKillBody(): string {
  const at = appSource.indexOf('async function onKill(')
  const end = appSource.indexOf('\n}\n', at)
  return appSource.slice(at, end)
}

describe('onKill for a pipeline pane', () => {
  const fn = onKillBody()

  it('sends pipeline.slot_unspawn only for a pane with a slot', () => {
    expect(fn).toMatch(
      /const slotUnspawn = markRemoved && pane\?\.origin === 'pipeline' && !!pane\.slotLabel && stageIndex >= 0/,
    )
    expect(fn).toMatch(/if \(slotUnspawn\) \{\s*await sendQuiet<ProjectPayload>\('pipeline\.slot_unspawn'/)
  })

  it('falls back to manual_pane.unspawn when there is no slot to unspawn', () => {
    const gate = fn.slice(0, fn.indexOf("'manual_pane.unspawn'"))
    expect(gate).toMatch(/pane != null && \(pane\.origin !== 'pipeline' \|\| !slotUnspawn\)\) \{\s*const unspawned = await sendQuiet<ProjectPayload[^(]*>\($/)
  })
})
