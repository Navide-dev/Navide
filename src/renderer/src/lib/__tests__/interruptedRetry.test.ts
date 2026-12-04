import { describe, expect, it } from 'vitest'
import {
  INTERRUPTED_RETRY_DELAYS_MS,
  classifyResumeFailure,
  retryInterruptedResumes,
  type InterruptedAttempt,
} from '../interruptedRetry'

// 12-04 Windows report: after a relaunch under load, interrupted panes that
// failed (resume queue / terminal.create timeouts) or were over the cap of 6
// stayed down until someone woke each one by hand.

function harness(script: Record<string, InterruptedAttempt['outcome'][]>, errors: Record<string, string> = {}) {
  const log: string[] = []
  const sleeps: number[] = []
  const tries = new Map<string, number>()
  let running = 0
  let maxRunning = 0
  const attempt = async (id: string): Promise<InterruptedAttempt> => {
    running++
    maxRunning = Math.max(maxRunning, running)
    log.push(`try ${id}`)
    await Promise.resolve()
    running--
    const n = tries.get(id) ?? 0
    tries.set(id, n + 1)
    const outcome = script[id]?.[n] ?? 'failed'
    if (outcome === 'gone') return { outcome }
    if (outcome === 'failed') return { outcome, id, error: errors[id] ?? null }
    return { outcome, id }
  }
  const sleep = async (ms: number): Promise<void> => {
    sleeps.push(ms)
    log.push(`sleep ${ms}`)
  }
  return { log, sleeps, tries, attempt, sleep, maxRunning: () => maxRunning }
}

describe('retryInterruptedResumes', () => {
  it('retries a failed pane with 5s, 15s, 45s backoff until it comes back', async () => {
    const h = harness({ a: ['failed', 'resumed'] })
    const out = await retryInterruptedResumes([{ id: 'a' }], [], {
      attempt: h.attempt, sleep: h.sleep, batchSize: 6, concurrency: 4,
    })
    expect(INTERRUPTED_RETRY_DELAYS_MS).toEqual([5_000, 15_000, 45_000])
    expect(h.sleeps).toEqual([5_000, 15_000])
    expect(out.get('a')).toEqual({ resumed: true, id: 'a' })
  })

  it('gives up after three retries and names the last failure', async () => {
    const h = harness({}, { q: 'resume spawn queue timed out after 45s', c: 'request terminal.create timeout', o: 'boom' })
    const out = await retryInterruptedResumes([{ id: 'q' }, { id: 'c' }, { id: 'o' }], [], {
      attempt: h.attempt, sleep: h.sleep, batchSize: 6, concurrency: 4,
    })
    expect(h.tries.get('q')).toBe(3)
    expect(out.get('q')).toEqual({ resumed: false, id: 'q', reason: 'queue-timeout' })
    expect(out.get('c')).toEqual({ resumed: false, id: 'c', reason: 'create-timeout' })
    expect(out.get('o')).toEqual({ resumed: false, id: 'o', reason: 'failed' })
  })

  it('follows the pane to the id its last attempt left it under', async () => {
    let n = 0
    const seen: string[] = []
    const out = await retryInterruptedResumes([{ id: 'p0' }], [], {
      attempt: async (id) => {
        seen.push(id)
        n++
        return n < 3 ? { outcome: 'failed', id: `p${n}` } : { outcome: 'resumed', id: `p${n}` }
      },
      sleep: async () => {},
      batchSize: 6,
      concurrency: 4,
    })
    expect(seen).toEqual(['p0', 'p1', 'p2'])
    expect(out.get('p0')).toEqual({ resumed: true, id: 'p3' })
  })

  it('never fights a manual open: a taken-over pane is not tried again', async () => {
    const h = harness({ a: ['taken-over'] })
    const out = await retryInterruptedResumes([{ id: 'a' }], [], {
      attempt: h.attempt, sleep: h.sleep, batchSize: 6, concurrency: 4,
    })
    expect(h.tries.get('a')).toBe(1)
    expect(out.get('a')).toEqual({ resumed: true, id: 'a' })
  })

  it('drops a pane that was closed meanwhile', async () => {
    const h = harness({ a: ['gone'] })
    const out = await retryInterruptedResumes([{ id: 'a' }], [], {
      attempt: h.attempt, sleep: h.sleep, batchSize: 6, concurrency: 4,
    })
    expect(out.has('a')).toBe(false)
  })

  it('brings the panes over the cap back in batches of the cap', async () => {
    const ids = Array.from({ length: 14 }, (_, i) => `o${i}`)
    const script = Object.fromEntries(ids.map((id) => [id, ['resumed' as const]]))
    const h = harness(script)
    const out = await retryInterruptedResumes([], ids, {
      attempt: h.attempt, sleep: h.sleep, batchSize: 6, concurrency: 4,
    })
    expect(h.maxRunning()).toBeLessThanOrEqual(4)
    expect(h.log.filter((l) => l.startsWith('try'))).toEqual(ids.map((id) => `try ${id}`))
    expect([...out.values()].every((f) => f.resumed)).toBe(true)
    expect(h.sleeps).toEqual([])
  })

  it('a failure inside a batch is retried without holding up the next batch', async () => {
    const order: string[] = []
    let release: () => void = () => {}
    const backoff = new Promise<void>((resolve) => { release = resolve })
    const run = retryInterruptedResumes([], ['a', 'b'], {
      attempt: async (id) => {
        order.push(id)
        return id === 'a' && order.filter((x) => x === 'a').length === 1
          ? { outcome: 'failed', id }
          : { outcome: 'resumed', id }
      },
      sleep: () => backoff,
      batchSize: 1,
      concurrency: 1,
    })
    for (let i = 0; i < 10; i++) await Promise.resolve()
    // a's backoff has not ended, and the next batch (b) has already gone.
    expect(order).toEqual(['a', 'b'])
    release()
    const out = await run
    expect(order).toEqual(['a', 'b', 'a'])
    expect(out.get('a')).toEqual({ resumed: true, id: 'a' })
    expect(out.get('b')).toEqual({ resumed: true, id: 'b' })
  })
})

describe('classifyResumeFailure', () => {
  it('tells queue and create timeouts from anything else', () => {
    expect(classifyResumeFailure('resume spawn queue timed out after 45s')).toBe('queue-timeout')
    expect(classifyResumeFailure('request terminal.create timeout')).toBe('create-timeout')
    expect(classifyResumeFailure('spawn-failed')).toBe('failed')
    expect(classifyResumeFailure(null)).toBe('failed')
  })
})
