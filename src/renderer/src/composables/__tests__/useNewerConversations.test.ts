import { describe, expect, it, vi } from 'vitest'
import { conversationTime, newerCardMode, type NewerSessions } from '../../lib/newerConversations'
import { useNewerConversations, type ConversationPane } from '../useNewerConversations'

const entry = (...newer: NewerSessions['newer']): NewerSessions => ({
  pane_id: 'p', current: { session_id: 'old', last_at: '2026-12-25T01:00:00Z' }, newer,
})
const row = (session_id: string, current_went_on = false) => ({ session_id, last_at: '2026-12-25T02:00:00Z', current_went_on })
const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

function setup(over: Partial<ConversationPane> = {}, answers: Record<string, unknown> = {}) {
  const pane: ConversationPane = { id: 'p', name: 'Planning', workspacePath: '/ws', sessionId: 'old', realized: true, ended: false, ...over }
  const state = { free: true, failure: undefined as string | undefined }
  const newer = new Map<string, NewerSessions>()
  const deps = {
    pane: (id: string) => (id === 'p' || id === pane.id ? pane : null),
    paneIds: () => ['p'],
    newer,
    send: vi.fn(async (type: string) => (type in answers ? answers[type] : { ok: true })) as never,
    setChosen: vi.fn((_id: string, sessionId: string | undefined) => { pane.chosenSessionId = sessionId }),
    settle: vi.fn(),
    free: () => state.free,
    restart: vi.fn(async (_id: string, sessionId: string) => {
      if (state.failure === undefined) Object.assign(pane, { sessionId, chosenSessionId: undefined })
      return state.failure
    }),
    open: vi.fn(async () => true),
    holder: vi.fn(() => ''),
    notify: vi.fn(),
  }
  return { pane, state, newer, deps, send: deps.send as ReturnType<typeof vi.fn>, api: useNewerConversations(deps) }
}

describe('newerCardMode', () => {
  it('offers one, lets several be chosen, and never guesses when both went on', () => {
    expect(newerCardMode([])).toBe('none')
    expect(newerCardMode([row('a')])).toBe('offer')
    expect(newerCardMode([row('a'), row('b')])).toBe('several')
    expect(newerCardMode([row('a', true)])).toBe('pick')
  })
})

describe('conversationTime', () => {
  const now = new Date(2026, 11, 25, 14, 0)
  it('names today and yesterday, dates the rest, and is empty without a time', () => {
    expect(conversationTime(new Date(2026, 11, 25, 12, 33).toISOString(), 'zh-TW', now)).toBe('今天 12:33')
    expect(conversationTime(new Date(2026, 11, 24, 18, 20).toISOString(), 'en-US', now)).toBe('Yesterday 18:20')
    expect(conversationTime(new Date(2026, 11, 20, 9, 5).toISOString(), 'en-US', now)).toBe('12/20 09:05')
    expect(conversationTime('', 'en-US', now)).toBe('')
    expect(conversationTime('nope', 'en-US', now)).toBe('')
  })
})

describe('useNewerConversations', () => {
  it('offers what is known to be newer, and reads the last sentences', async () => {
    const t = setup({}, { 'pane.session_last_text': { text: 'done' } })
    expect(t.api.offer('p')).toBe(false)
    t.newer.set('old', entry(row('a')))
    expect(t.api.offer('p')).toBe(true)
    await flush()
    expect(t.api.cards.get('p')).toMatchObject({ mode: 'offer', texts: { old: 'done', a: 'done' } })
  })

  it('lists every other conversation from the menu, and says when there is none', async () => {
    const t = setup({}, { 'pane.other_sessions': { current: entry().current, others: [] } })
    await t.api.openAll('p')
    expect(t.api.cards.get('p')?.mode).toBe('none')
    const down = setup({}, { 'pane.other_sessions': null })
    await down.api.openAll('p')
    expect(down.api.cards.has('p')).toBe(false)
    expect(down.deps.notify).toHaveBeenCalledWith('unavailable', 'Planning')
  })

  it('records staying with every one passed over, and restarts nothing', async () => {
    const t = setup()
    t.newer.set('old', entry(row('a'), row('b')))
    t.api.offer('p')
    t.api.keep('p')
    await flush()
    expect(t.send).toHaveBeenCalledWith('pane.choose_session', { workspace_path: '/ws', pane_id: 'p', session_id: 'old', over: ['a', 'b'] })
    expect(t.deps.settle).toHaveBeenCalledWith('p', undefined)
    expect(t.deps.restart).not.toHaveBeenCalled()
    expect(t.newer.has('old')).toBe(false)
    expect(t.api.cards.has('p')).toBe(false)
  })

  it('restarts a pane whose CLI ended when the user stays, and only puts the card away on a closed one', async () => {
    const ended = setup({ ended: true })
    ended.newer.set('old', entry(row('a')))
    ended.api.offer('p')
    ended.api.keep('p')
    await flush()
    expect(ended.deps.restart).toHaveBeenCalledWith('p', 'old')
    expect(ended.deps.notify).not.toHaveBeenCalled()

    const closed = setup({ realized: false })
    closed.newer.set('old', entry(row('a')))
    closed.api.offer('p')
    closed.api.keep('p')
    await flush()
    expect(closed.deps.settle).toHaveBeenCalledWith('p', undefined)
    expect(closed.deps.open).not.toHaveBeenCalled()
    expect(closed.api.cards.has('p')).toBe(false)
  })

  it('follows a pane opened while the answer was on its way', async () => {
    const t = setup({ realized: false })
    t.newer.set('old', entry(row('a')))
    t.api.offer('p')
    const answered = t.api.choose('p', 'a')
    Object.assign(t.pane, { id: 'p2', realized: true })
    await answered
    expect(t.deps.setChosen).toHaveBeenCalledWith('p2', 'a')
    expect(t.deps.restart).toHaveBeenCalledWith('p2', 'a')
    expect(t.api.cards.size).toBe(0)
  })

  it('keeps a running pane as it is until it is free, then moves it once', async () => {
    const t = setup()
    t.state.free = false
    t.newer.set('old', entry(row('a')))
    t.api.offer('p')
    await t.api.choose('p', 'a')
    t.api.tick()
    await flush()
    expect(t.pane.chosenSessionId).toBe('a')
    expect(t.deps.restart).not.toHaveBeenCalled()
    t.state.free = true
    t.api.tick()
    t.api.tick()
    await flush()
    expect(t.deps.restart).toHaveBeenCalledTimes(1)
    expect(t.deps.restart).toHaveBeenCalledWith('p', 'a')
    expect(t.deps.notify).toHaveBeenCalledWith('moved', 'Planning')
  })

  it('tries again at once when the pane turned busy', async () => {
    const t = setup({ chosenSessionId: 'a' })
    t.state.failure = 'busy'
    t.api.tick()
    await flush()
    t.state.failure = undefined
    t.api.tick()
    await flush()
    expect(t.deps.restart).toHaveBeenCalledTimes(2)
    expect(t.deps.notify).toHaveBeenCalledExactlyOnceWith('moved', 'Planning')
  })

  it('tries a failed switch a few times, then says so once and keeps the choice', async () => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(1_000_000)
    try {
      const t = setup({ chosenSessionId: 'a' })
      t.state.failure = 'probe-failed'
      t.api.tick()
      await flush()
      t.api.tick() // too early
      await flush()
      expect(t.deps.restart).toHaveBeenCalledTimes(1)
      for (let i = 1; i <= 8; i++) {
        clock.mockReturnValue(1_000_000 + i * 5000)
        t.api.tick()
        await flush()
      }
      expect(t.deps.restart).toHaveBeenCalledTimes(7)
      expect(t.deps.notify).toHaveBeenCalledExactlyOnceWith('failed', 'Planning')
      expect(t.pane.chosenSessionId).toBe('a')
      expect(t.deps.setChosen).not.toHaveBeenCalled()
      // Picking again starts over.
      t.state.failure = undefined
      t.newer.set('old', entry(row('a')))
      t.api.offer('p')
      await t.api.choose('p', 'a')
      expect(t.deps.notify).toHaveBeenLastCalledWith('moved', 'Planning')
    } finally {
      clock.mockRestore()
    }
  })

  it('restarts a pane whose CLI ended, though the backend already moved it', async () => {
    const t = setup()
    t.newer.set('old', entry(row('a')))
    t.api.offer('p')
    const answered = t.api.choose('p', 'a')
    t.pane.sessionId = 'a' // session.detected lands before the answer
    await answered
    expect(t.deps.restart).toHaveBeenCalledWith('p', 'a')
  })

  it('never puts two panes on one conversation', async () => {
    const t = setup()
    t.newer.set('old', entry(row('a')))
    t.api.offer('p')
    t.deps.holder.mockReturnValue('Review') // it picked the same one and waits
    await t.api.choose('p', 'a')
    expect(t.send).not.toHaveBeenCalledWith('pane.choose_session', expect.anything())
    expect(t.api.cards.get('p')).toMatchObject({ error: 'held-by', heldBy: 'Review' })
    expect(t.pane.chosenSessionId).toBeUndefined()

    const late = setup({ chosenSessionId: 'a' })
    late.deps.holder.mockReturnValue('Review') // taken while this one was busy
    late.api.tick()
    await flush()
    expect(late.deps.restart).not.toHaveBeenCalled()
    expect(late.pane.chosenSessionId).toBe('a')
  })

  it('opens a placeholder on the picked conversation', async () => {
    const t = setup({ realized: false })
    t.newer.set('old', entry(row('a')))
    t.api.offer('p')
    await t.api.choose('p', 'a')
    expect(t.deps.settle).toHaveBeenCalledWith('p', 'a')
    expect(t.deps.open).toHaveBeenCalledWith('p')
    expect(t.deps.restart).not.toHaveBeenCalled()
  })

  it('stays open on a refusal, and drops a conversation that is gone', async () => {
    const held = setup({}, { 'pane.choose_session': { ok: false, reason: 'held-elsewhere' } })
    held.newer.set('old', entry(row('a')))
    held.api.offer('p')
    await held.api.choose('p', 'a')
    // The only one offered is taken: the list, so there is something to choose.
    expect(held.api.cards.get('p')).toMatchObject({ error: 'held', busy: false, mode: 'pick' })
    held.deps.holder.mockReturnValue('Review')
    await held.api.choose('p', 'a')
    expect(held.api.cards.get('p')).toMatchObject({ error: 'held-by', heldBy: 'Review' })

    const gone = setup({}, { 'pane.choose_session': { ok: false, reason: 'no-session' } })
    gone.newer.set('old', entry(row('a'), row('b')))
    gone.api.offer('p')
    await gone.api.choose('p', 'a')
    expect(gone.api.cards.get('p')).toMatchObject({ error: 'failed', mode: 'offer', entry: { newer: [{ session_id: 'b' }] } })
  })

  it('takes all: only panes with one to go on in, opening nothing and telling nothing itself', async () => {
    const closed = setup({ realized: false })
    closed.newer.set('old', entry(row('a')))
    expect(await closed.api.takeAll(['p', 'gone'])).toBe(1)
    expect(closed.deps.settle).toHaveBeenCalledWith('p', 'a')
    expect(closed.deps.open).not.toHaveBeenCalled()

    const idle = setup()
    idle.newer.set('old', entry(row('a')))
    expect(await idle.api.takeAll(['p'])).toBe(1)
    expect(idle.deps.notify).not.toHaveBeenCalled()

    for (const newer of [[row('a'), row('b')], [row('a', true)]]) {
      const several = setup()
      several.newer.set('old', entry(...newer))
      expect(await several.api.takeAll(['p'])).toBe(0)
      expect(several.send).not.toHaveBeenCalled()
      expect(several.api.cards.size).toBe(0)
      several.api.offer('p')
      const open = several.api.cards.get('p')
      await several.api.takeAll(['p'])
      expect(several.api.cards.get('p')).toBe(open)
    }
  })

  it('opens a pane whose CLI still runs, then restarts it on the pick under its new id', async () => {
    const t = setup({ realized: false }, { 'pane.choose_session': { ok: true, restart_needed: true } })
    t.deps.open.mockImplementation(async () => { Object.assign(t.pane, { id: 'p2', realized: true }); return true })
    t.newer.set('old', entry(row('a')))
    t.api.offer('p')
    expect(await t.api.choose('p', 'a')).toBe(true)
    expect(t.deps.settle).toHaveBeenCalledWith('p', undefined)
    expect(t.deps.restart).toHaveBeenCalledExactlyOnceWith('p2', 'a')
    expect(t.deps.notify).toHaveBeenCalledExactlyOnceWith('moved', 'Planning')
  })

  describe('answered from a chat', () => {
    const asked = (over: Partial<ConversationPane> = {}, answers: Record<string, unknown> = {}, ...newer: NewerSessions['newer']) => {
      const t = setup(over, answers)
      t.newer.set('old', entry(...(newer.length ? newer : [row('a')])))
      return t
    }

    it('moves or keeps the pane as the card does, showing none', async () => {
      const t = asked()
      expect(await t.api.answerFromChat('p', 'old', 'a', false)).toBe('moved')
      expect(t.send.mock.calls).toEqual([['pane.choose_session', { workspace_path: '/ws', pane_id: 'p', session_id: 'a', over: [] }]])
      expect(t.api.cards.size).toBe(0)
      const kept = asked()
      expect(await kept.api.answerFromChat('p', 'old', 'a', true)).toBe('kept')
      expect(kept.send.mock.calls).toEqual([['pane.choose_session', { workspace_path: '/ws', pane_id: 'p', session_id: 'old', over: ['a'] }]])
      expect(kept.deps.restart).not.toHaveBeenCalled()
    })

    it('says when the pane moves only once it is free', async () => {
      const t = asked()
      t.state.free = false
      expect(await t.api.answerFromChat('p', 'old', 'a', false)).toBe('waiting')
      expect(t.pane.chosenSessionId).toBe('a')
    })

    it('does not say moved when the pane could not be opened', async () => {
      const t = asked({ realized: false })
      t.deps.settle.mockImplementation((_id: string, movedTo?: string) => { if (movedTo) t.pane.sessionId = movedTo })
      t.deps.open.mockResolvedValue(false)
      expect(await t.api.answerFromChat('p', 'old', 'a', false)).toBe('failed')
      expect(t.deps.open).toHaveBeenCalledExactlyOnceWith('p')
      expect(t.pane.sessionId).toBe('a')
      // Pressed again: it is opened again, and nothing is chosen anew.
      expect(await t.api.answerFromChat('p', 'old', 'a', false)).toBe('failed')
      t.deps.open.mockImplementation(async () => { t.pane.realized = true; return true })
      expect(await t.api.answerFromChat('p', 'old', 'a', true)).toBe('chosen')
      expect(t.deps.open).toHaveBeenCalledTimes(2)
      expect(await t.api.answerFromChat('p', 'old', 'a', false)).toBe('moved')
      expect(t.send).toHaveBeenCalledTimes(1)
      // Open by now: an old button does nothing.
      expect(await t.api.answerFromChat('p', 'old', 'a', false)).toBe('chosen')
      expect(t.deps.open).toHaveBeenCalledTimes(3)
    })

    it('does not promise a later move for a pane left unopened with its CLI running', async () => {
      const t = asked({ realized: false }, { 'pane.choose_session': { ok: true, restart_needed: true } })
      t.state.free = false
      t.deps.open.mockResolvedValue(false)
      expect(await t.api.answerFromChat('p', 'old', 'a', false)).toBe('failed')
      expect(t.pane.chosenSessionId).toBe('a')
      t.deps.open.mockImplementation(async () => { Object.assign(t.pane, { id: 'p2', realized: true }); return true })
      expect(await t.api.answerFromChat('p', 'old', 'a', false)).toBe('waiting')
      expect(t.send).toHaveBeenCalledTimes(1)
    })

    it('says moved when opening the pane already put it on the pick', async () => {
      const t = asked({ realized: false }, { 'pane.choose_session': { ok: true, restart_needed: true } })
      t.deps.open.mockImplementation(async () => {
        Object.assign(t.pane, { id: 'p2', realized: true, sessionId: 'a', chosenSessionId: undefined })
        return true
      })
      expect(await t.api.answerFromChat('p', 'old', 'a', false)).toBe('moved')
      expect(t.deps.restart).not.toHaveBeenCalled()
    })

    it('does nothing when it is no longer the same question', async () => {
      for (const [t, keep, said] of [
        [asked({ sessionId: 'a' }), false, 'chosen'],
        [asked({ chosenSessionId: 'a' }), true, 'chosen'],
        [setup(), false, 'chosen'],
        [asked({}, {}, row('b')), true, 'more'],
        [asked({}, {}, row('a'), row('b')), true, 'more'],
        [asked({}, {}, row('a', true)), false, 'more'],
      ] as const) {
        expect(await t.api.answerFromChat('p', 'old', 'a', keep)).toBe(said)
        expect(t.send).not.toHaveBeenCalled()
      }
    })

    it('takes one answer at a time, the card in the pane included', async () => {
      const t = asked()
      t.api.offer('p')
      const both = [t.api.answerFromChat('p', 'old', 'a', false), t.api.answerFromChat('p', 'old', 'a', true), t.api.choose('p', 'a')]
      expect(await Promise.all(both)).toEqual(['moved', 'chosen', false])
      expect(t.deps.restart).toHaveBeenCalledTimes(1)
      expect(t.api.cards.size).toBe(0)
    })

    it('tells a conversation in use from an answer that did not go through', async () => {
      const held = asked({}, { 'pane.choose_session': { ok: false, reason: 'held-elsewhere' } })
      expect(await held.api.answerFromChat('p', 'old', 'a', false)).toBe('held')
      const down = asked({}, { 'pane.choose_session': null })
      expect(await down.api.answerFromChat('p', 'old', 'a', false)).toBe('failed')
      expect(down.api.cards.size).toBe(0)
      expect(down.newer.has('old')).toBe(true)
    })
  })

  it('does not take a pane for moved while its CLI still runs unopened', async () => {
    const t = setup({ realized: false }, { 'pane.choose_session': { ok: true, restart_needed: true } })
    t.state.free = false
    t.newer.set('old', entry(row('a')))
    expect(await t.api.takeAll(['p'])).toBe(0)
    expect(t.pane.chosenSessionId).toBe('a')
    expect(t.deps.settle).toHaveBeenCalledWith('p', undefined)
    expect(t.deps.open).not.toHaveBeenCalled()
  })

  it('takes all: a busy pane is not counted, and says so itself once it moved', async () => {
    const t = setup()
    t.state.free = false
    t.newer.set('old', entry(row('a')))
    expect(await t.api.takeAll(['p'])).toBe(0)
    expect(t.pane.chosenSessionId).toBe('a')
    t.state.free = true
    t.api.tick()
    await flush()
    expect(t.deps.notify).toHaveBeenCalledExactlyOnceWith('moved', 'Planning')
  })

  it('drops the card once the pane is on another conversation', () => {
    const t = setup()
    t.newer.set('old', entry(row('a')))
    t.api.offer('p')
    t.pane.sessionId = 'elsewhere'
    t.api.tick()
    expect(t.api.cards.has('p')).toBe(false)
  })
})
