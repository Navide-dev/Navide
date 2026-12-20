import { describe, expect, it } from 'vitest'
import { registryBusy } from './paneBusyReport'

describe('registryBusy', () => {
  it('reports a pane whose CLI has ended as not busy', () => {
    // VM 12-11: an exited pane kept busy=true in cli_get_status, so
    // cli_wait_idle on it could only time out.
    expect(registryBusy(false, 'exited')).toBe(false)
  })

  it('reports a pane whose CLI never started as not busy', () => {
    // 12-18: a pane whose create failed on a full disk sat in error with
    // busy=true for nine hours, so cli_send and cli_wait_idle waited on it.
    expect(registryBusy(false, 'error')).toBe(false)
  })

  it('reports a live pane as busy exactly when a message would wait', () => {
    expect(registryBusy(false, 'running')).toBe(true)
    expect(registryBusy(false, 'idle')).toBe(true)
    expect(registryBusy(true, 'idle')).toBe(false)
    expect(registryBusy(false, 'starting')).toBe(true)
  })
})
