// goose's approval is answered in steps (arrows, then Enter). Each step after
// the first goes in only while the same select is still on screen.
import { describe, expect, it } from 'vitest'
import { stillOnMenu, writeAnswerSteps } from '../paneAnswerKeys'

const APPROVAL = [
  '◆  Goose would like to call the above tool, do you allow?',
  '│  ● Allow (Allow the tool call once)',
  '│  ○ Always Allow',
  '│  ○ Deny',
  '│  ○ Cancel',
  '└',
].join('\n')

describe('goose: between the steps of an answer', () => {
  it('holds while the same select is up, the cursor moved', () => {
    const moved = APPROVAL.replace('● Allow (Allow the tool call once)', '○ Allow').replace('○ Always Allow', '● Always Allow (Always allow the tool call)')
    expect(stillOnMenu(APPROVAL, 'awaiting', moved)).toBe(true)
  })

  it('stops when the select was replaced by another question', () => {
    const other = ['◆  Pick a provider', '│  ● Anthropic', '│  ○ OpenAI', '│  ○ Ollama', '└'].join('\n')
    expect(stillOnMenu(APPROVAL, 'awaiting', other)).toBe(false)
  })

  it('stops when the same select now asks about another tool call', () => {
    const before = ['─── shell | developer ───', 'command: ls', '', APPROVAL].join('\n')
    const after = ['─── shell | developer ───', 'command: rm -rf build', '', APPROVAL].join('\n')
    expect(stillOnMenu(before, 'awaiting', before)).toBe(true)
    expect(stillOnMenu(before, 'awaiting', after)).toBe(false)
  })

  it('stops when a line far up in the same tool call changed', () => {
    const call = (target: string) =>
      ['─── shell | developer ───', `command: deploy ${target}`, 'line 2', 'line 3', 'line 4', 'line 5', '', APPROVAL].join('\n')
    expect(stillOnMenu(call('staging'), 'awaiting', call('staging'))).toBe(true)
    expect(stillOnMenu(call('staging'), 'awaiting', call('production'))).toBe(false)
  })

  it('stops when the select has other rows, or is gone', () => {
    expect(stillOnMenu(APPROVAL, 'awaiting', APPROVAL.replace('│  ○ Cancel\n', ''))).toBe(false)
    expect(stillOnMenu(APPROVAL, 'awaiting', '◇  Goose would like to call the above tool, do you allow?\n│  Allow\n')).toBe(false)
  })

  it('writes no more keys once the select changed', async () => {
    const written: string[] = []
    const other = ['◆  Pick a provider', '│  ● Anthropic', '│  ○ OpenAI', '│  ○ Ollama', '│  ○ Groq', '└'].join('\n')
    const result = await writeAnswerSteps({
      steps: ['\x1b[B', '\x1b[B', '\r'],
      menu: APPROVAL,
      read: () => ({ displayStatus: 'awaiting', screen: other }),
      write: async (data) => {
        written.push(data)
        return { ok: true }
      },
      gapMs: 0,
    })
    expect(result).toBe('prompt-changed')
    expect(written).toEqual(['\x1b[B'])
  })
})

describe('goose: the hint on the cursor row', () => {
  it('counts toward whether a row lasts', async () => {
    const { resolveAnswerKeys } = await import('../paneAnswerKeys')
    const sessionAllow = APPROVAL.replace('● Allow (Allow the tool call once)', '● Allow (for this session)')
    const answer = { kind: 'permission', choice: 'allow' } as const
    expect(resolveAnswerKeys({ agentKey: 'goose', displayStatus: 'awaiting', awaitingKind: 'permission', screen: sessionAllow, answer }).ok).toBe(false)
  })
})
