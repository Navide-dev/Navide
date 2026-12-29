import { describe, expect, it, vi } from 'vitest'
import { CARRIED_DRAFT_TIMEOUT_MS, createCarriedDrafts, draftOfPanes, readCarriedDraft, switchCarryText, type SwitchCarry } from '../switchCarryOver'

describe('readCarriedDraft', () => {
  it('takes the prompt an interrupt put back along as it was sent, and nothing else the terminal did not see typed', () => {
    const sent = 'first line\nsecond line'
    expect(readCarriedDraft('claude', 'first line second\nline', '', sent)).toEqual({ text: sent, exact: true })
    expect(readCarriedDraft('claude', 'run the tests', '', sent)).toEqual({ text: 'run the tests', exact: false })
    // Typed again after it was sent: what was typed counts.
    expect(readCarriedDraft('claude', 'and this', 'and this', sent)).toEqual({ text: 'and this', exact: true })
  })

  it.each([
    ['an empty box', '', 'old text', 'none'],
    ['a line as typed', 'fix the bug', 'fix the bug', { text: 'fix the bug', exact: true }],
    ['a typed line break the box shows as a wrap', 'one two', 'one\ntwo', { text: 'one\ntwo', exact: true }],
    ['a collapsed paste with its tracked content', 'see [Pasted text #1 +3 lines] now', 'see a\nb\nc\nd now', { text: 'see a\nb\nc\nd now', exact: true }],
    ['a collapsed paste nobody kept', 'see [Pasted text #1 +3 lines]', 'see', 'unreadable'],
    ['a paste alone, next to a line typed before it', '[Pasted text #1 +40 lines]', 'half a line I typed', 'unreadable'],
    ['a paste of fewer lines than it says', '[Pasted text #1 +3 lines]', 'a\nb\nc', 'unreadable'],
    ['a paste that does not say how long it is', '[Pasted text #1]', 'half a line I typed', 'unreadable'],
    ['two pastes', '[Pasted text #1 +1 lines] and [Pasted text #2 +2 lines]', 'a\nb and c\r\nd\r\ne', { text: 'a\nb and c\r\nd\r\ne', exact: true }],
    ['an image', '[Image #1] what is this', 'what is this', 'unreadable'],
    ['an image alone, next to a line typed before it', '[Image #1]', 'half a line I typed', 'unreadable'],
    ['an image by its path', 'look at [Image #1]', "look at '/tmp/a shot.PNG'", { text: "look at '/tmp/a shot.PNG'", exact: true }],
    ['a box cut off at the edge', 'the end of it', 'the start and the end of it', { text: 'the start and the end of it', exact: false }],
    ['a line edited in the CLI', 'fix the other bug', 'fix the bug', { text: 'fix the other bug', exact: true }],
    ['a suggestion nobody typed', 'run the tests', '', { text: 'run the tests', exact: false }],
  ])('claude: %s', (_what, box, typed, want) => {
    expect(readCarriedDraft('claude', box, typed)).toEqual(want)
  })

  it('any other CLI: a box that differs from what was typed is only kept to look at', () => {
    expect(readCarriedDraft('codex', 'placeholder', 'fix')).toEqual({ text: 'placeholder', exact: false })
  })

  it('no reader: the tracked text is kept to look at, and nothing tracked is unreadable', () => {
    expect(readCarriedDraft('gemini', null, 'fix')).toEqual({ text: 'fix', exact: false })
    expect(readCarriedDraft('gemini', null, ' ')).toBe('unreadable')
  })
})

describe('draftOfPanes', () => {
  /** What two panes on one CLI know of its box. */
  const of = (box: string | null, a: string, b: string, agent = 'claude') =>
    draftOfPanes([a, b].map((typed) => readCarriedDraft(agent, box, typed)), [a, b])

  it.each([
    ['typed in one', 'half a line', 'half a line', '', { text: 'half a line', exact: true }],
    ['typed in one after the other', 'fix the bug', 'fix ', 'the bug', { text: 'fix the bug', exact: true }],
    ['typed in one, the other line was sent long ago', 'half a line', 'sent before', 'half a line', { text: 'half a line', exact: true }],
    ['typed in none', '', '', '', 'none'],
    ['a paste nobody kept', '[Pasted text #1 +3 lines]', 'half', '', 'unreadable'],
  ])('%s', (_what, box, a, b, want) => {
    expect(of(box, a, b)).toEqual(want)
    expect(of(box, b, a)).toEqual(want)
  })

  it.each([
    ['a box cut off at the edge', 'claude', 'ends here and this', 'the start of it ends here', 'and this'],
    ['a box Navide cannot read', 'gemini', null, 'first', 'second'],
  ])('keeps both lines when no pane knows all: %s', (_what, agent, box, a, b) => {
    const draft = of(box, a, b, agent) as { text: string; exact: boolean }
    expect(draft.exact).toBe(false)
    expect(draft.text).toContain(a)
    expect(draft.text).toContain(b)
  })
})

describe('draftOfPanes, a paste of as many lines sent from another pane before', () => {
  it.each([['old\n2\n3', 'new\n2\n3'], ['new\n2\n3', 'old\n2\n3']])('puts neither back into the box, and keeps both: %j, %j', (a, b) => {
    const draft = draftOfPanes([a, b].map((typed) => readCarriedDraft('claude', '[Pasted text #2 +2 lines]', typed)), [a, b])
    expect(draft).toEqual({ text: `${a}\n${b}`, exact: false })
  })
})

describe('switchCarryText', () => {
  const t = (key: string, params?: Record<string, unknown>): string => `${key.split('.')[1]}${params ? JSON.stringify(params) : ''}`
  const carry = (over: Partial<SwitchCarry> = {}): SwitchCarry => ({ draft: null, question: false, background: [], inTurn: false, ...over })

  it('says nothing when nothing was cut off', () => {
    expect(switchCarryText('B', carry({ draft: { text: 'x', exact: true } }), t)).toBeNull()
  })

  it('names what was cut off, and never the typed text', () => {
    const text = switchCarryText('B', carry({ draft: { text: 'secret', exact: true }, question: true, background: ['b1', 'b2'], inTurn: true }), t)!
    expect(text.split('\n')).toEqual([
      '[Navide] carry-switched{"account":"B"}', 'carry-question', 'carry-background{"tasks":"b1, b2"}', 'carry-turn',
    ])
  })

  it('goes behind the text of a pane the limit stopped, which speaks of the turn itself', () => {
    expect(switchCarryText('B', carry({ inTurn: true }), t, 'LIMIT')).toBe('LIMIT')
    expect(switchCarryText('B', carry({ inTurn: true, background: ['b1'] }), t, 'LIMIT')).toBe('LIMIT\ncarry-background{"tasks":"b1"}')
  })
})

describe('createCarriedDrafts', () => {
  const deps = (over: Partial<Record<'typedIn' | 'ready' | 'put', boolean>> = {}) => ({
    typedIn: () => over.typedIn ?? false, ready: () => over.ready ?? true, put: vi.fn(() => over.put ?? true), keep: vi.fn(),
  })

  it('puts a draft back once, when the pane is ready, under its newest id', () => {
    const drafts = createCarriedDrafts()
    drafts.arm('p1', 'text', 0)
    drafts.tick(1, deps({ ready: false }))
    drafts.rekey('p1', 'p2', 2)
    const d = deps()
    drafts.tick(3, d)
    drafts.tick(4, d)
    expect(d.put.mock.calls).toEqual([['p2', 'text']])
    expect(d.keep).not.toHaveBeenCalled()
  })

  it.each([['the person typed meanwhile', { typedIn: true }, 1], ['it never got ready', { ready: false }, CARRIED_DRAFT_TIMEOUT_MS]])('keeps it instead when %s', (_why, over, at) => {
    const drafts = createCarriedDrafts()
    drafts.arm('p', 'text', 0)
    const d = deps(over)
    drafts.tick(at, d)
    expect(d.put).not.toHaveBeenCalled()
    expect(d.keep).toHaveBeenCalledWith('p', 'text')
    expect(drafts.size()).toBe(0)
  })
})
