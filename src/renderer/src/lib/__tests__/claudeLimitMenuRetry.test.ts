import { describe, expect, it, vi } from 'vitest'
import { CONTINUE_RETRY_POLL_MS, CONTINUE_RETRY_TIMEOUT_MS, leaveLimitMenuAndResume, typeContinueWhenReady } from '../claudeLimitMenu'

const MENU = [
  "You've hit your limit · resets 4pm",
  'What do you want to do?',
  '❯ 1. Stop and wait for limit to reset',
  '  2. Wait here, then continue automatically at 4pm',
  '  3. Switch to usage credits',
  'Enter to confirm · Esc to cancel',
].join('\n')

function clock() {
  let t = 0
  return { now: () => t, sleep: vi.fn(async (ms: number) => { t += ms }) }
}

describe('typeContinueWhenReady (fix 4)', () => {
  it('the first try failing is retried once the pane is ready, and reports it went in', async () => {
    const c = clock()
    const results = [false, true]
    const send = vi.fn(async () => results.shift() ?? false)
    expect(await typeContinueWhenReady({ ready: () => true, send, ...c })).toBe(true)
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('waits for the pane to be ready before typing', async () => {
    const c = clock()
    const send = vi.fn(async () => true)
    let polls = 0
    expect(await typeContinueWhenReady({ ready: () => ++polls > 3, send, ...c })).toBe(true)
    expect(send).toHaveBeenCalledTimes(1)
  })

  it('stops at its bound and reports that nothing went in', async () => {
    const c = clock()
    const send = vi.fn(async () => false)
    expect(await typeContinueWhenReady({ ready: () => true, send, ...c })).toBe(false)
    expect(send.mock.calls.length).toBeLessThanOrEqual(CONTINUE_RETRY_TIMEOUT_MS / CONTINUE_RETRY_POLL_MS + 1)
  })

  it('is bounded even when the clock does not move', async () => {
    const send = vi.fn(async () => false)
    expect(await typeContinueWhenReady({ ready: () => false, send, now: () => 0, sleep: async () => {} })).toBe(false)
  })

  it('through the menu: a resume that fails once still ends resumed', async () => {
    let screen = MENU
    const c = clock()
    const results = [false, true]
    const outcome = await leaveLimitMenuAndResume({
      read: () => screen,
      write: () => { screen = '> ' },
      sleep: c.sleep,
      resume: () => typeContinueWhenReady({ ready: () => true, send: async () => results.shift() ?? false, ...c }),
    })
    expect(outcome).toBe('resumed')
  })
})
