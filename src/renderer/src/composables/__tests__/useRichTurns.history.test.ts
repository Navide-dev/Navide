// The rich view's backfill: `rich.history` read on request and merged with
// the live `agent.activity` turns, with its state for the view to show.
import { describe, expect, it, vi } from 'vitest'
import { createRichTurns } from '../useRichTurns'

type Handler = (payload: unknown) => void

function make(send: (type: string, payload: Record<string, unknown>) => Promise<unknown>, accepts = (id: string) => id === 'p1') {
  const handlers: Handler[] = []
  const store = createRichTurns(
    {
      on: ((event: string, h: Handler) => { if (event === 'agent.activity') handlers.push(h) }) as never,
      send: send as never,
    },
    { accepts }
  )
  return { store, emit: (p: unknown) => handlers.forEach((h) => h(p)) }
}

const page = (start: number, n: number) => ({
  ok: true,
  payload: { ok: true, start, total: start + n, turns: Array.from({ length: n }, (_, i) => ({ index: start + i, prompt: `p${start + i}`, reply: `r${start + i}` })) },
})

describe('createRichTurns – history', () => {
  it('reads the newest page and merges it with live turns, without repeats', async () => {
    const send = vi.fn().mockResolvedValue(page(8, 2))
    const { store, emit } = make(send)
    emit({ pane_id: 'p1', event_type: 'agent_active', detail: 'user', text: 'p9' })
    emit({ pane_id: 'p1', event_type: 'turn_complete', text: 'r9' })
    expect(store.historyFor('p1').status).toBe('idle')
    const pending = store.load('p1')
    expect(store.historyFor('p1')).toMatchObject({ status: 'loading', busy: true })
    await pending
    expect(send).toHaveBeenCalledWith('rich.history', { pane_id: 'p1', limit: 50 })
    expect(store.turnsFor('p1').map((t) => t.prompt)).toEqual(['p8', 'p9'])
    expect(store.historyFor('p1')).toMatchObject({ status: 'ready', busy: false, error: '' })
    expect(store.hasOlder('p1')).toBe(true)
  })

  it('reads the page before the oldest turn shown, and keeps more turns for it', async () => {
    const send = vi.fn().mockResolvedValueOnce(page(60, 50)).mockResolvedValueOnce(page(10, 50))
    const { store } = make(send)
    await store.load('p1')
    await store.loadOlder('p1')
    expect(send).toHaveBeenLastCalledWith('rich.history', { pane_id: 'p1', limit: 50, before: 60 })
    expect(store.turnsFor('p1')).toHaveLength(100)
    expect(store.turnsFor('p1')[0].seq).toBe(10)
  })

  it('has nothing older to read once the first turn of the log is shown', async () => {
    const send = vi.fn().mockResolvedValue(page(0, 3))
    const { store } = make(send)
    await store.load('p1')
    expect(store.hasOlder('p1')).toBe(false)
    await store.loadOlder('p1')
    expect(send).toHaveBeenCalledTimes(1)
  })

  it('reads again once a pane that had no session yet reports activity (--resume restore)', async () => {
    const send = vi.fn()
      .mockResolvedValueOnce({ ok: true, payload: { ok: false, error: 'no-session' } })
      .mockResolvedValueOnce(page(0, 2))
    const { store, emit } = make(send)
    await store.load('p1')
    expect(store.historyFor('p1')).toMatchObject({ status: 'error', error: 'no-session' })
    emit({ pane_id: 'p1', event_type: 'agent_active', detail: 'user', text: 'p2' })
    await vi.waitFor(() => expect(store.historyFor('p1').status).toBe('ready'))
    expect(send).toHaveBeenCalledTimes(2)
    expect(store.turnsFor('p1').map((t) => t.prompt)).toEqual(['p0', 'p1', 'p2'])
  })

  it('reports the backend\'s reason and keeps the live turns', async () => {
    const send = vi.fn().mockResolvedValue({ ok: true, payload: { ok: false, error: 'no-session' } })
    const { store, emit } = make(send)
    emit({ pane_id: 'p1', event_type: 'turn_complete', text: 'live' })
    await store.load('p1')
    expect(store.historyFor('p1')).toMatchObject({ status: 'error', error: 'no-session', busy: false })
    expect(store.turnsFor('p1').map((t) => t.reply)).toEqual(['live'])
  })

  it('a transport failure is a failed read, not a crash', async () => {
    const { store } = make(vi.fn().mockRejectedValue(new Error('closed')))
    await store.load('p1')
    expect(store.historyFor('p1')).toMatchObject({ status: 'error', error: 'scan-failed' })
  })

  it('never asks for a pane it does not keep turns for (a sign-in pane)', async () => {
    const send = vi.fn()
    const { store } = make(send)
    await store.load('login-pane')
    expect(send).not.toHaveBeenCalled()
  })

  it('drops a read that lands after the pane was forgotten', async () => {
    let resolve!: (v: unknown) => void
    const { store } = make(() => new Promise((r) => (resolve = r)))
    const pending = store.load('p1')
    store.forget('p1')
    resolve(page(0, 2))
    await pending
    expect(store.turnsFor('p1')).toEqual([])
    expect(store.historyFor('p1').status).toBe('idle')
  })

  it('one read at a time per pane', async () => {
    const send = vi.fn().mockResolvedValue(page(0, 1))
    const { store } = make(send)
    await Promise.all([store.load('p1'), store.load('p1')])
    expect(send).toHaveBeenCalledTimes(1)
  })
})
