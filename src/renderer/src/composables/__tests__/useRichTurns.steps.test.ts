// Live steps: `agent.activity` events that carry entries but no text (a tool
// call, its output, mid-turn words) still reach the open turn.
import { describe, expect, it } from 'vitest'
import { createRichTurns } from '../useRichTurns'

type Handler = (payload: unknown) => void

function make() {
  const handlers: Handler[] = []
  const store = createRichTurns(
    { on: ((event: string, h: Handler) => { if (event === 'agent.activity') handlers.push(h) }) as never, send: (async () => ({})) as never },
    { accepts: (id: string) => id === 'p1' }
  )
  return { store, emit: (p: unknown) => handlers.forEach((h) => h(p)) }
}

describe('createRichTurns – live steps', () => {
  it('adds text-less step events to the running turn', () => {
    const { store, emit } = make()
    emit({ pane_id: 'p1', event_type: 'agent_active', detail: 'user', text: 'go' })
    emit({ pane_id: 'p1', event_type: 'agent_active', detail: 'assistant', text: '', entries: [{ kind: 'tool_call', id: 'a', name: 'Bash', input: '{}' }] })
    emit({ pane_id: 'p1', event_type: 'agent_active', detail: 'user', entries: [{ kind: 'tool_result', id: 'a', output: 'ok' }] })
    expect(store.turnsFor('p1')).toHaveLength(1)
    expect(store.turnsFor('p1')[0].steps?.map((s) => s.kind)).toEqual(['tool_call', 'tool_result'])
  })

  it('still ignores events with neither text nor entries, and other panes', () => {
    const { store, emit } = make()
    emit({ pane_id: 'p1', event_type: 'agent_active', detail: 'assistant', text: '', entries: [] })
    emit({ pane_id: 'p2', event_type: 'agent_active', detail: 'assistant', entries: [{ kind: 'text', text: 'x' }] })
    expect(store.turnsFor('p1')).toHaveLength(0)
    expect(store.turnsFor('p2')).toHaveLength(0)
  })
})
