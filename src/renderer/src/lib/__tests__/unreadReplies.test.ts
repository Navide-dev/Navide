import { describe, expect, it } from 'vitest'
import { parseMessages, parseSpawns } from '../agentMessaging'
import { createUnreadReplies, UNREAD_REPLY_WAIT_MS } from '../unreadReplies'

const to = (name: string, words = 'done'): string => `---MSG-START--- to: ${name}\n${words}\n---MSG-END---`

describe('unread replies', () => {
  it('forgets a turn once the transcript brings its words, and only that one', () => {
    const r = createUnreadReplies()
    r.note('p', to('a'), 100, 300)
    r.note('p', to('b'), 200, 400)
    expect(r.read('p', to('a'), 150)).toBe(to('a'))
    expect(r.waitsUntil('p')).toBe(400 + UNREAD_REPLY_WAIT_MS)
    expect(r.take('p', 500)).toEqual([to('b')])
    expect(r.waitsUntil('p')).toBe(0)
    expect(r.unsent('p')).toBe(undefined)
  })

  it('knows the words given out when the transcript brings them late, under the new id too, once', () => {
    const r = createUnreadReplies()
    r.note('p', to('a'), 100, 300)
    expect(r.take('p', 300)).toEqual([to('a')])
    r.rekey('p', 'q')
    expect(r.read('q', to('a'), 150)).toBe('')
    // The same words of a later turn are a message of their own.
    expect(r.read('q', to('a'), 400)).toBe(to('a'))
  })

  it('goes by the messages, not by the text around them', () => {
    const r = createUnreadReplies()
    r.note('p', `All set.\n\n${to('a')}`, 100, 300)
    expect(r.take('p', 300)).toEqual([`All set.\n\n${to('a')}`])
    // The transcript's copy of the turn has one more text block, and one more message in it.
    expect(r.read('p', `Looking.\n${to('b')}\nAll set.\n${to('a')}`, 250)).toBe(to('b'))
    r.note('p', to('c'), 500, 600)
    r.read('p', `Looking.\n${to('c')}\n`, 550)
    expect(r.take('p', 700)).toEqual([])
  })

  it('is over a turn once the transcript brings a later one', () => {
    const r = createUnreadReplies()
    r.note('p', to('a'), 100, 300)
    r.read('p', 'something else', 350)
    expect(r.waitsUntil('p')).toBe(0)
    expect(r.unsent('p')).toBe(undefined)
    // It never showed the message: sent or not, nobody can tell.
    expect(r.take('p', 400)).toEqual([])
    expect(r.unsent('p')?.kept).toEqual([{ to: 'a', paneId: 'a', text: 'done', state: 'unconfirmed' }])
  })

  it('does not wait for words the transcript brought before the hook', () => {
    const r = createUnreadReplies()
    r.read('p', to('a'), 150)
    r.note('p', to('a'), 100, 300)
    r.note('p', null, 100, 300)
    expect(r.waitsUntil('p')).toBe(0)
  })

  it('stays unsent while only a copy of the conversation it was in is read', () => {
    const r = createUnreadReplies()
    r.note('p', null, 200, 300)
    r.take('p', 300, 'old')
    r.rekey('p', 'q')
    r.read('q', 'the next turn', 900, 'copy')
    expect(r.unsent('q')?.unknownSince).toBe(200)
    r.read('q', to('a'), 250, 'old')
    expect(r.unsent('q')).toBe(undefined)
  })

  it('is unsent from the restart on when the hook did not say the words, until the transcript brings that turn', () => {
    const r = createUnreadReplies()
    r.note('p', null, 200, 300)
    expect(r.unsent('p')).toBe(undefined)
    expect(r.take('p', 300)).toEqual([])
    r.rekey('p', 'q')
    r.read('q', 'an earlier turn', 150)
    expect(r.unsent('q')?.kept).toEqual([])
    expect(r.unsent('q')?.unknownSince).toBe(200)
    r.read('q', '', 250)
    expect(r.unsent('q')).toBe(undefined)
  })

  it('keeps back what was for a pane that no longer has the name, and says so until the next restart', () => {
    const ids: Record<string, string> = { a: 'pane-a', b: 'pane-b' }
    const r = createUnreadReplies((name) => ids[name] ?? null)
    r.note('p', `${to('a')}\n${to('b')}\n${to('elsewhere/c')}`, 100, 300)
    ids.a = 'another'
    expect(r.take('p', 300)).toEqual([to('b')])
    expect(r.unsent('p')?.kept).toEqual([
      { to: 'a', paneId: 'pane-a', text: 'done', state: 'not-sent' },
      { to: 'elsewhere/c', paneId: null, text: 'done', state: 'not-sent' },
    ])
    // Nor does it go to the new holder of the name when the transcript brings it.
    expect(r.read('p', to('a'), 150)).toBe('')
    expect(r.unsent('p')?.kept).toHaveLength(2)
    // One this window cannot place goes by its name then, once.
    expect(r.read('p', to('elsewhere/c'), 150)).toBe(to('elsewhere/c'))
    expect(r.unsent('p')?.kept).toHaveLength(1)
    // Tried again before the pane was restarted: still kept back.
    expect(r.take('p', 900)).toEqual([])
    expect(r.unsent('p')?.kept).toHaveLength(1)
    r.rekey('p', 'p2')
    expect(r.unsent('p2')?.kept).toHaveLength(1)
    expect(r.take('p2', 1_900)).toEqual([])
    expect(r.unsent('p2')).toBe(undefined)
  })

  it('still opens the pane the last words ask for when one of their messages is kept back', () => {
    const ids: Record<string, string> = { a: 'pane-a', b: 'pane-b' }
    const r = createUnreadReplies((name) => ids[name] ?? null)
    const spawn = '---SPAWN-START---\nagent: claude\nname: helper\ntask: look into it\nand report\n---SPAWN-END---'
    r.note('p', `Two things.\n${to('a')}\n${spawn}\n${to('b')}`, 100, 300)
    ids.a = 'another'
    const [text] = r.take('p', 300)
    expect(parseMessages(text).map((m) => m.target)).toEqual(['b'])
    expect(parseSpawns(text)).toEqual([{ agent: 'claude', name: 'helper', task: 'look into it\nand report' }])
    expect(r.unsent('p')?.kept.map((k) => k.to)).toEqual(['a'])
    // The transcript's copy opens it no second time.
    expect(r.read('p', `Two things.\n${to('a')}\n${spawn}\n${to('b')}`, 250)).toBe('')
  })

  it('marks what cannot be told from old words, and sends none of it', () => {
    const r = createUnreadReplies((name) => (name === 'chat' ? '' : name))
    r.note('session:s', to('a'), 0, 300)
    r.heldBack('session:s', 'p', `${to('a')}\n${to('chat')}`, [], 300)
    expect(r.unsent('p')?.kept).toEqual([{ to: 'a', paneId: 'a', text: 'done', state: 'unconfirmed' }])
    // What the turn wrote before its last words too, and each of it once.
    const items = [{ text: to('b'), timestamp: '' }]
    for (const text of ['', to('a')]) r.heldBack('session:s', 'p', text, items, 300)
    expect(r.unsent('p')?.kept.map((k) => [k.to, k.state])).toEqual([['a', 'unconfirmed'], ['b', 'unconfirmed']])
    expect(r.claimTurn('session:s', 'p', '').text).toBe('')
    expect(r.take('p', 400)).toEqual([])
    expect(r.unsent('p')).toBe(undefined)
  })
})
