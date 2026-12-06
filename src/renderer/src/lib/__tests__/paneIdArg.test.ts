import { describe, expect, it } from 'vitest'
import { missingPaneIdMessage, unknownPaneIdError } from '../paneIdArg'

describe('missingPaneIdMessage', () => {
  it('names the paneId key when the argument is missing', () => {
    const msg = missingPaneIdMessage('ui.pane.focus', {})
    expect(msg).toContain('"paneId"')
    expect(msg).toContain('{"paneId": "<id>"}')
  })

  it('names the key it got instead when the caller sent pane_id', () => {
    // A caller copying cli_list_targets' pane_id key was told it sent a pane
    // name — the wrong mistake to point at.
    const msg = missingPaneIdMessage('ui.pane.focus', { pane_id: '00000000-0000-0000-0000-000000000000' })
    expect(msg).toContain('got "pane_id" instead')
    expect(msg).toContain('{"paneId": "<id>"}')
    expect(msg).not.toContain('not a pane name')
  })

  it.each(['paneid', 'PaneId', 'pane-id', 'paneIds', 'id'])('recognizes %s as a misnamed paneId', (key) => {
    expect(missingPaneIdMessage('ui.pane.close', { [key]: 'x' })).toContain(`got "${key}" instead`)
  })

  it('does not blame an unrelated key', () => {
    const msg = missingPaneIdMessage('ui.pane.rename', { name: 'worker' })
    expect(msg).not.toContain('instead')
    expect(msg).toContain('requires "paneId"')
  })

  it('shows the array form for actions that take several ids', () => {
    expect(missingPaneIdMessage('ui.pane.reclaim', undefined, true)).toContain('{"paneId": ["<id>", ...]}')
  })
})

describe('unknownPaneIdError', () => {
  it('carries the unknown-pane-id code and the id', () => {
    const err = unknownPaneIdError('ui.pane.focus', 'p-gone') as Error & { code?: string; params?: unknown }
    expect(err.code).toBe('unknown-pane-id')
    expect(err.params).toEqual({ paneId: 'p-gone' })
    expect(err.message).toContain('"p-gone"')
  })
})
