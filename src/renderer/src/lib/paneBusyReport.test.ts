import { describe, expect, it } from 'vitest'
import { registryBusy } from './paneBusyReport'

describe('registryBusy', () => {
  it('reports a pane whose CLI has ended as not busy', () => {
    // VM 12-11: an exited pane kept busy=true in cli_get_status, so
    // cli_wait_idle on it could only time out.
    expect(registryBusy(false, 'exited')).toBe(false)
  })

  it('reports a live pane as busy exactly when a message would wait', () => {
    expect(registryBusy(false, 'running')).toBe(true)
    expect(registryBusy(false, 'idle')).toBe(true)
    expect(registryBusy(true, 'idle')).toBe(false)
    expect(registryBusy(false, 'starting')).toBe(true)
  })
})
