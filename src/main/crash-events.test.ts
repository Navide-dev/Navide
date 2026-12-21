import { describe, expect, it } from 'vitest'
import {
  backendExitEvent,
  childProcessGoneEvent,
  createCrashEventReporter,
  MAIN_UNCAUGHT_EVENT,
  MAX_QUEUED_CRASH_EVENTS,
  rendererGoneEvent,
  type CrashEvent,
} from './crash-events'

describe('crash events', () => {
  it('maps a renderer and a child process going away, skipping clean exits', () => {
    expect(rendererGoneEvent({ reason: 'crashed', exitCode: 5 })).toEqual({ kind: 'renderer_gone', reason: 'crashed', exit_code: 5, code: 'renderer.gone' })
    expect(rendererGoneEvent({ reason: 'clean-exit', exitCode: 0 })).toBeNull()
    expect(childProcessGoneEvent({ type: 'GPU', reason: 'oom', exitCode: 1 })).toEqual({ kind: 'child_process_gone', reason: 'oom', exit_code: 1, code: 'child.gpu' })
    expect(childProcessGoneEvent({ type: 'Pepper Plugin', reason: 'crashed', exitCode: 2 })?.code).toBe('child.pepper_plugin')
    expect(childProcessGoneEvent({ type: 'Utility', reason: 'clean-exit', exitCode: 0 })).toBeNull()
  })

  it('maps a backend exit and an uncaught main exception to fixed codes only', () => {
    expect(backendExitEvent(3, null)).toEqual({ kind: 'backend_exit', reason: 'crashed', exit_code: 3, code: 'backend.exit' })
    expect(backendExitEvent(null, 'SIGKILL')).toEqual({ kind: 'backend_exit', reason: 'killed', exit_code: 0, code: 'backend.exit' })
    expect(MAIN_UNCAUGHT_EVENT).toEqual({ kind: 'main_uncaught', reason: 'crashed', exit_code: 0, code: 'main.uncaught' })
  })

  it('holds events while no backend can take them and sends them once one registers', async () => {
    const delivered: CrashEvent[] = []
    let up = false
    const reporter = createCrashEventReporter((event) => {
      if (!up) return null
      delivered.push(event)
      return Promise.resolve()
    })
    reporter.report(backendExitEvent(1, null))
    reporter.report(null)
    expect(delivered).toEqual([])
    expect(reporter.pending()).toBe(1)
    up = true
    reporter.flush()
    expect(delivered).toEqual([backendExitEvent(1, null)])
    expect(reporter.pending()).toBe(0)
  })

  it('holds an event whose send failed, and caps the queue', async () => {
    const reporter = createCrashEventReporter(() => Promise.reject(new Error('timeout')))
    for (let i = 0; i < MAX_QUEUED_CRASH_EVENTS + 5; i += 1) reporter.report(MAIN_UNCAUGHT_EVENT)
    await Promise.resolve()
    await Promise.resolve()
    expect(reporter.pending()).toBe(MAX_QUEUED_CRASH_EVENTS)
  })
})
