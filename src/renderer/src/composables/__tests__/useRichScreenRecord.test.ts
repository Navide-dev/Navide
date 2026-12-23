// Recording a readerless pane's turns: Navide's prompts and the screen text
// each turn added, sent as `rich.record`; never the person's keystrokes.
import { describe, expect, it, vi } from 'vitest'
import { createRichScreenRecord } from '../useRichScreenRecord'

function make(recorded = true) {
  const send = vi.fn().mockResolvedValue({ ok: true })
  let screen = 'welcome\n> '
  const rec = createRichScreenRecord({
    send,
    recordedIn: (id) => (recorded && id === 'p1' ? '/ws' : null),
    readScreen: () => screen,
  })
  return {
    rec, send,
    setScreen: (s: string) => { screen = s },
    sent: () => send.mock.calls.map(([, p]) => [p.kind, p.text]),
  }
}

describe('createRichScreenRecord', () => {
  it('records a prompt Navide sent and, at the turn end, what the turn added', () => {
    const { rec, send, setScreen, sent } = make()
    rec.turnState('p1', 'idle')
    rec.prompt('p1', 'fix it')
    rec.turnState('p1', 'working')
    setScreen('welcome\n> fix it\nFixed.\n> ')
    rec.turnState('p1', 'idle')
    expect(sent()).toEqual([['prompt', 'fix it'], ['reply', 'Fixed.']])
    expect(send).toHaveBeenCalledWith('rich.record', { pane_id: 'p1', workspace_path: '/ws', kind: 'prompt', text: 'fix it' })
  })

  it('keeps a turn the person started as the screen showed it, prompt line included', () => {
    const { rec, setScreen, sent } = make()
    rec.turnState('p1', 'idle')
    rec.turnState('p1', 'working')
    rec.turnState('p1', 'working')
    setScreen('welcome\n> hello\nHi!')
    rec.turnState('p1', 'idle')
    rec.turnState('p1', 'working')
    setScreen('welcome\n> hello\nHi!\nmore')
    rec.turnState('p1', 'idle')
    expect(sent()).toEqual([['reply', '> hello\nHi!'], ['reply', 'more']])
  })

  it('sends nothing for a turn that added nothing, or for a pane it does not record', () => {
    const a = make()
    a.rec.turnState('p1', 'idle')
    a.rec.turnState('p1', 'working')
    a.rec.turnState('p1', 'idle')
    expect(a.send).not.toHaveBeenCalled()

    const b = make(false)
    b.rec.turnState('p1', 'idle')
    b.rec.prompt('p1', 'x')
    b.rec.turnState('p1', 'working')
    b.setScreen('changed')
    b.rec.turnState('p1', 'idle')
    expect(b.send).not.toHaveBeenCalled()
  })
})
