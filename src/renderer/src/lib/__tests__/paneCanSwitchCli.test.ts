import { describe, expect, it } from 'vitest'
import { paneCanSwitchCli } from '../paneCanSwitchCli'

// Which panes offer "Switch CLI": the pane menu item, the title-bar chip and
// the chip under the Formatted view's input all ask this one check.
describe('paneCanSwitchCli', () => {
  const cli = { agentKey: 'claude', isLogin: false, realized: true }

  it('offers it for a running CLI pane', () => {
    expect(paneCanSwitchCli(cli)).toBe(true)
    expect(paneCanSwitchCli({ agentKey: 'codex' })).toBe(true)
  })

  it('hides it for a terminal, a sign-in pane and a pane not opened yet', () => {
    expect(paneCanSwitchCli({ ...cli, agentKey: 'terminal' })).toBe(false)
    expect(paneCanSwitchCli({ ...cli, isLogin: true })).toBe(false)
    expect(paneCanSwitchCli({ ...cli, realized: false })).toBe(false)
  })
})
