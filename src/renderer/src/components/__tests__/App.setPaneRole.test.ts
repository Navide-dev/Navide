import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// onSetRole — the pane header's role picker. App.vue cannot be mounted by this
// suite, so the wiring is asserted against the source (same approach as
// App.placePane.test.ts): the pick is persisted, injected as a pure role prompt
// (never the kickoff), clearing sends nothing, and shell / pipeline panes are
// not offered the picker.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function fn(name: string): string {
  const start = appSource.indexOf(`function ${name}(`)
  expect(start, `function ${name} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n}\n', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

describe('onSetRole — set or change the role of an open pane', () => {
  const body = fn('onSetRole')

  it('does nothing when the role does not change', () => {
    expect(body).toContain("if (!pane || pane.roleKey === roleKey) return")
  })

  it('persists the pick on the pane record', () => {
    expect(body).toContain("sendQuiet('pane.set_role', { workspace_path: ws, pane_id: pane.id, role: roleKey })")
  })

  it('injects the role prompt alone, after persisting', () => {
    const persistAt = body.indexOf("sendQuiet('pane.set_role'")
    const injectAt = body.indexOf('await injectPane(paneId, role.system_prompt, `role:${role.label}`)')
    expect(injectAt).toBeGreaterThan(persistAt)
    expect(body).not.toContain('kickoffPrompt')
  })

  it('sends nothing for a cleared role and marks the injection skipped', () => {
    expect(body).toContain("const role = roleKey ? rolesApi.find(roleKey) : undefined")
    expect(body).toContain("pane.injectionStatus = roleKey ? 'failed' : 'skipped'")
  })

  it('offers the picker to manual CLI panes only (TerminalPane hides it on shells)', () => {
    expect(appSource).toContain(
      `:set-role="p.origin === 'pipeline' ? undefined : (key: string) => onSetRole(p.id, key)"`,
    )
  })
})
