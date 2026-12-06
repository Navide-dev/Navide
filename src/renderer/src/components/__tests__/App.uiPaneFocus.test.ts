// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// ui.pane.focus with an id no pane has used to note a view jump, clear the
// focus and answer ok — the caller read that as "the pane is on screen". App.vue
// cannot be mounted by the suite, so the handler is asserted against the source
// the way the other App.*.test.ts files do; the messages themselves are
// unit-tested in lib/__tests__/paneIdArg.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function command(name: string): string {
  const start = appSource.indexOf(`registerCommand('${name}'`)
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n})\n', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

describe('ui.pane.focus', () => {
  it('names the paneId key when the argument is missing or misnamed', () => {
    expect(command('ui.pane.focus')).toContain("throw new Error(missingPaneIdMessage('ui.pane.focus', args))")
  })

  it('refuses an unknown id with a coded error before anything moves', () => {
    const body = command('ui.pane.focus')
    const guard = body.indexOf("if (!panes.value.some((p) => p.id === paneId)) throw unknownPaneIdError('ui.pane.focus', paneId)")
    expect(guard).toBeGreaterThan(-1)
    expect(guard).toBeLessThan(body.indexOf('noteViewJump('))
    expect(guard).toBeLessThan(body.indexOf('onFocusPane(paneId)'))
  })
})
