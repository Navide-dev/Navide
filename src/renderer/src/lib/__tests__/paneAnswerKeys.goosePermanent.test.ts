// goose's Always Allow: the user's own answer in a private chat may press it;
// a group chat and an agent (no allowPermanent) never do.
import { describe, expect, it } from 'vitest'
import { optionScopesFor, resolveAnswerKeys, type PaneAnswer } from '../paneAnswerKeys'

const DOWN = '\x1b[B'

const APPROVAL = [
  '◆  Goose would like to call the above tool, do you allow?',
  '│  ● Allow (Allow the tool call once)',
  '│  ○ Always Allow',
  '│  ○ Deny',
  '│  ○ Cancel',
  '└',
].join('\n')

function resolve(answer: PaneAnswer, allowPermanent?: boolean) {
  return resolveAnswerKeys({ agentKey: 'goose', displayStatus: 'awaiting', awaitingKind: 'permission', screen: APPROVAL, answer, allowPermanent })
}

describe('goose: how long each row lasts', () => {
  it('says Always Allow lasts and the other rows do not', () => {
    expect(optionScopesFor('goose', ['Allow', 'Always Allow', 'Deny', 'Cancel'])).toEqual(['once', 'permanent', 'once', 'once'])
  })

  it('says nothing of rows it does not know', () => {
    expect(optionScopesFor('goose', ['Anthropic', 'OpenAI'])).toEqual([null, null])
  })
})

describe('goose: pressing Always Allow', () => {
  it('goes to that row for the user in a private chat', () => {
    expect(resolve({ kind: 'question', option: 2 }, true)).toEqual({ ok: true, keys: `${DOWN}\r`, steps: [DOWN, '\r'] })
  })

  it('is refused without allowPermanent (a group chat, an agent)', () => {
    expect(resolve({ kind: 'question', option: 2 }).ok).toBe(false)
    expect(resolve({ kind: 'question', option: 2 }, false).ok).toBe(false)
  })

  it('"allow" still presses the one-time row', () => {
    expect(resolve({ kind: 'permission', choice: 'allow' }, true)).toEqual({ ok: true, keys: '\r', steps: ['\r'] })
  })
})
