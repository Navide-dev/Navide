// Crash events for the backend's opt-in crash reports (telemetry.crash_event).
// Only these four fixed fields ever leave main: no message text, no stack, no
// window or pane ids. The backend drops them while crash reports are off, so
// main always sends. Electron-free so it can be unit tested.

export type CrashKind = 'renderer_gone' | 'child_process_gone' | 'backend_exit' | 'main_uncaught'

export interface CrashEvent {
  kind: CrashKind
  reason: string
  exit_code: number
  code: string
}

export const CRASH_EVENT_TYPE = 'telemetry.crash_event'

/** Backend codes match ^[a-z0-9_.]{1,64}$. */
function cleanCode(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9_.]/g, '_').slice(0, 64)
}

export function rendererGoneEvent(details: { reason: string; exitCode: number }): CrashEvent | null {
  if (details.reason === 'clean-exit') return null
  return { kind: 'renderer_gone', reason: details.reason, exit_code: details.exitCode, code: 'renderer.gone' }
}

export function childProcessGoneEvent(details: { type: string; reason: string; exitCode: number }): CrashEvent | null {
  if (details.reason === 'clean-exit') return null
  return { kind: 'child_process_gone', reason: details.reason, exit_code: details.exitCode, code: cleanCode(`child.${details.type}`) }
}

export function backendExitEvent(code: number | null, signal: string | null): CrashEvent {
  return { kind: 'backend_exit', reason: signal ? 'killed' : 'crashed', exit_code: code ?? 0, code: 'backend.exit' }
}

export const MAIN_UNCAUGHT_EVENT: CrashEvent = { kind: 'main_uncaught', reason: 'crashed', exit_code: 0, code: 'main.uncaught' }

/** At most this many events wait in memory for a backend to come back. */
export const MAX_QUEUED_CRASH_EVENTS = 50

/**
 * `send` returns null while no backend session can take the event; it is then
 * held in memory and sent by `flush()` (call it when a session registers). A
 * send that fails in transit is held the same way.
 */
export function createCrashEventReporter(send: (event: CrashEvent) => Promise<unknown> | null): {
  report(event: CrashEvent | null): void
  flush(): void
  pending(): number
} {
  const queue: CrashEvent[] = []
  const hold = (event: CrashEvent): void => {
    queue.push(event)
    if (queue.length > MAX_QUEUED_CRASH_EVENTS) queue.shift()
  }
  const report = (event: CrashEvent | null): void => {
    if (!event) return
    const sent = send(event)
    if (!sent) {
      hold(event)
      return
    }
    void sent.catch(() => hold(event))
  }
  return {
    report,
    flush() {
      for (const event of queue.splice(0)) report(event)
    },
    pending: () => queue.length,
  }
}
