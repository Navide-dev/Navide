// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Every action that names one pane by id refuses an id this window does not
// have with the coded error unknown-pane-id, so a caller (an agent, the
// scheduler judging target_gone) can tell "no such pane" from any other
// failure. ui.pane.close used to run onKill and answer ok for any id;
// ui.messaging.settleRead answered settled for any id; the rest threw an
// uncoded "not found". App.vue cannot be mounted by the suite, so the handlers
// are asserted against the source like the other App.*.test.ts files.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function command(name: string): string {
  const start = appSource.indexOf(`registerCommand('${name}'`)
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n})\n', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

const ACTIONS = [
  'ui.pane.close',
  'ui.pane.getStatus',
  'ui.groupPeers',
  'ui.pane.place',
  'ui.pane.rename',
  'ui.pane.open',
  'ui.pane.interrupt',
  'ui.pane.reconnectMcp',
  'ui.pane.chooseConversation',
  'ui.pane.setModel',
  'ui.pane.listModels',
  'ui.pane.sendKeys',
  'ui.pane.minimize',
  'ui.pane.collapse',
  'ui.pane.mute',
  'ui.messaging.readIncoming',
  'ui.messaging.settleRead',
] as const

describe('pane actions refuse an unknown pane id with a code', () => {
  for (const action of ACTIONS) {
    it(`${action} throws unknownPaneIdError`, () => {
      const body = command(action)
      expect(body).toContain(`unknownPaneIdError('${action}', `)
      // No uncoded "not found" left beside it.
      expect(body).not.toMatch(/throw new Error\(`[^`]*not found`\)/)
      expect(body).not.toContain('throw new Error(`unknown pane')
    })
  }

  it('ui.pane.close checks before anything is killed', () => {
    const body = command('ui.pane.close')
    const guard = body.indexOf("unknownPaneIdError('ui.pane.close', paneId)")
    expect(guard).toBeGreaterThan(-1)
    expect(guard).toBeLessThan(body.indexOf('await closePane(paneId)'))
  })

  it('ui.messaging.settleRead checks before settling, and answers only what it settled', () => {
    const body = command('ui.messaging.settleRead')
    const guard = body.indexOf("unknownPaneIdError('ui.messaging.settleRead', paneId)")
    expect(guard).toBeGreaterThan(-1)
    expect(guard).toBeLessThan(body.indexOf('messaging.settleIncomingRead('))
    expect(body).toContain('const settled = messaging.settleIncomingRead(')
    expect(body).toContain('return { settled }')
  })
})
