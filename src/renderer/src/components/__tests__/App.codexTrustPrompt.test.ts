// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Reads the source like the other App.*.test.ts files: mounting App starts
// its backend and terminal lifecycles. Which trust dialog Navide answers
// itself is pinned in lib/__tests__/startupPrompts.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(start: string, end: string): string {
  const at = appSource.indexOf(start)
  expect(at, start).toBeGreaterThan(-1)
  return appSource.slice(at, appSource.indexOf(end, at))
}

const poll = block('function pollAwaitingPanes(', '\n}\n')
const trust = block('function paneTrustPrompt(', '\n}\n')

describe("Codex's folder-trust dialog", () => {
  it('reads as awaiting only when it names a folder Navide leaves to the user', () => {
    expect(poll).toContain("|| (screenKey === 'codex' && /Trust this folder/.test(screen) && paneTrustPrompt(pane) === 'other-folder')")
    expect(trust).toContain("decideStartupPrompt(prompt, { navideDirs: [], workspace: pane.workspacePath }).action === 'block' ? 'other-folder' : 'own-folder'")
  })

  it('is judged in the same tick as the other boxes, before the screen watch applies it', () => {
    expect(poll.indexOf("paneTrustPrompt(pane) === 'other-folder'")).toBeLessThan(poll.indexOf('applyScreenWatch(ref, screenKey, boxOnScreen)'))
  })
})
