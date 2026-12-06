import { describe, expect, it } from 'vitest'
import { paneExitFault } from '../paneExitFault'

describe('paneExitFault — which CLI exits are worth a badge and a ledger entry', () => {
  it('flags a non-zero exit of an agent CLI', () => {
    expect(paneExitFault(1, 'claude', false, 1000)).toEqual({ code: 1, at: 1000 })
    expect(paneExitFault(139, 'codex', false, 5)).toEqual({ code: 139, at: 5 })
  })

  it('ignores a clean exit and an unknown code', () => {
    expect(paneExitFault(0, 'claude')).toBeNull()
    expect(paneExitFault(null, 'claude')).toBeNull()
    expect(paneExitFault(undefined, 'claude')).toBeNull()
  })

  it("leaves a plain terminal's shell alone: its exit code is the user's own", () => {
    expect(paneExitFault(1, 'terminal')).toBeNull()
  })

  it('leaves 127 from a missing CLI to the install prompt', () => {
    expect(paneExitFault(127, 'claude', true)).toBeNull()
    expect(paneExitFault(127, 'claude', false)).toEqual({ code: 127, at: expect.any(Number) })
  })

  it("leaves cmd.exe's 9009 for a missing CLI to the install prompt too", () => {
    expect(paneExitFault(9009, 'claude', true)).toBeNull()
  })

  it('still flags a 9009 the shell did not give for a missing CLI', () => {
    expect(paneExitFault(9009, 'claude', false, 7)).toEqual({ code: 9009, at: 7 })
  })
})
