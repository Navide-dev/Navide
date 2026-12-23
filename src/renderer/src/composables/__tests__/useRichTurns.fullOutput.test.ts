// "Show full output": one cut tool output read whole from the CLI's log
// (`rich.history` full with tool_id), in segments, held per turn and call.
import { describe, expect, it, vi } from 'vitest'
import { createRichTurns } from '../useRichTurns'
import type { RichTurn } from '../../lib/richTurns'

function make(send: (type: string, payload: Record<string, unknown>) => Promise<unknown>) {
  return createRichTurns({ on: (() => {}) as never, send: send as never }, { accepts: (id) => id === 'p1' })
}

const turn = { id: 7, seq: 120, prompt: 'run it', startedAt: '2026-12-16T01:00:00Z', reply: '' } as RichTurn

describe('createRichTurns – full output', () => {
  it('reads a call\'s output whole by its turn and tool id, segment by segment', async () => {
    const send = vi.fn()
      .mockResolvedValueOnce({ ok: true, payload: { ok: true, reply: 'abc', offset: 0, total: 5 } })
      .mockResolvedValueOnce({ ok: true, payload: { ok: true, reply: 'de', offset: 3, total: 5 } })
    const store = make(send)
    expect(store.fullOutputFor(7, 'big')).toBeNull()
    const pending = store.loadOutput('p1', turn, 'big')
    expect(store.fullOutputFor(7, 'big')?.status).toBe('loading')
    await pending
    expect(send).toHaveBeenNthCalledWith(1, 'rich.history', {
      pane_id: 'p1', full: true, offset: 0, index: 120, started_at: turn.startedAt, prompt: 'run it', tool_id: 'big',
    })
    expect(send.mock.calls[1][1]).toMatchObject({ offset: 3, tool_id: 'big' })
    expect(store.fullOutputFor(7, 'big')).toMatchObject({ status: 'ready', text: 'abcde' })
    // Asked again: already held, nothing sent.
    await store.loadOutput('p1', turn, 'big')
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('reports a failed read so it can be asked again, and lets go of a pane\'s outputs with the pane', async () => {
    const send = vi.fn().mockResolvedValue({ ok: true, payload: { ok: false, error: 'step-missing' } })
    const store = make(send)
    await store.loadOutput('p1', turn, 'gone')
    expect(store.fullOutputFor(7, 'gone')).toMatchObject({ status: 'error', error: 'step-missing' })
    store.forget('p1')
    expect(store.fullOutputFor(7, 'gone')).toBeNull()
  })

  it('never asks for a pane it does not hold or a turn it cannot find again', async () => {
    const send = vi.fn()
    const store = make(send)
    await store.loadOutput('p2', turn, 'big')
    await store.loadOutput('p1', { id: 8, prompt: '', reply: '' } as RichTurn, 'big')
    expect(send).not.toHaveBeenCalled()
  })
})
