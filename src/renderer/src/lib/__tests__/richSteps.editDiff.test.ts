// Edit, MultiEdit and Write calls as removed and added lines; to-do lists and
// questions put into words for the card header; MCP tool names made readable.
import { describe, expect, it } from 'vitest'
import { editDiff, headSummary, toolDisplayName } from '../richSteps'

const json = (o: unknown) => JSON.stringify(o, null, 2)

describe('editDiff', () => {
  it('turns an Edit into removed, added and unchanged lines', () => {
    const d = editDiff('Edit', json({ file_path: '/a.ts', old_string: 'a\nb\nc\n', new_string: 'a\nB\nc\n' }))
    expect(d).toEqual({
      parts: [[{ op: ' ', text: 'a' }, { op: '-', text: 'b' }, { op: '+', text: 'B' }, { op: ' ', text: 'c' }]],
      added: 1,
      removed: 1,
      newFile: false,
    })
  })

  it('gives a MultiEdit one part per edit and counts them all', () => {
    const d = editDiff('MultiEdit', json({ file_path: '/a.vue', edits: [
      { old_string: 'x', new_string: 'y' },
      { old_string: 'p', new_string: 'q\nr', replace_all: true },
    ] }))
    expect(d?.parts).toHaveLength(2)
    expect(d?.parts[1]).toEqual([{ op: '-', text: 'p' }, { op: '+', text: 'q' }, { op: '+', text: 'r' }])
    expect([d?.added, d?.removed]).toEqual([3, 2])
  })

  it('shows a Write as a new file, every line added', () => {
    const d = editDiff('Write', json({ file_path: '/t.ts', content: 'one\ntwo\n' }))
    expect(d).toEqual({ parts: [[{ op: '+', text: 'one' }, { op: '+', text: 'two' }]], added: 2, removed: 0, newFile: true })
  })

  it('gives up, so the card shows the input as it is, when the input is cut, unreadable or not a change', () => {
    const edit = json({ file_path: '/a', old_string: 'a', new_string: 'b' })
    expect(editDiff('Edit', edit, true)).toBeNull()
    expect(editDiff('Edit', '{"file_path": "/a", "old_str')).toBeNull()
    expect(editDiff('Edit', '{}')).toBeNull()
    expect(editDiff('Edit', json({ old_string: 'a' }))).toBeNull()
    expect(editDiff('MultiEdit', json({ edits: [] }))).toBeNull()
    expect(editDiff('MultiEdit', json({ edits: [{ old_string: 'a', new_string: 'b' }, { old_string: 'c' }] }))).toBeNull()
    expect(editDiff('Write', json({ file_path: '/a' }))).toBeNull()
    expect(editDiff('Bash', edit)).toBeNull()
    expect(editDiff('Edit', '["a"]')).toBeNull()
  })
})

describe('headSummary', () => {
  it('lists a to-do list, marking the item in progress', () => {
    expect(headSummary(json({ todos: [
      { content: 'Check the cart', status: 'in_progress', activeForm: 'Checking' },
      { content: 'Fix shipping', status: 'pending' },
      { status: 'pending' },
    ] }))).toEqual({ kind: 'todos', items: [{ text: 'Check the cart', active: true }, { text: 'Fix shipping', active: false }] })
  })

  it('gives the questions asked', () => {
    expect(headSummary(json({ questions: [{ question: 'How to show free shipping?', header: 'Shipping' }, { header: 'x' }] })))
      .toEqual({ kind: 'questions', texts: ['How to show free shipping?'] })
  })

  it('is null for anything else, so the usual summary stays', () => {
    expect(headSummary(json({ command: 'ls' }))).toBeNull()
    expect(headSummary(json({ todos: [] }))).toBeNull()
    expect(headSummary(json({ questions: [{}] }))).toBeNull()
    expect(headSummary('not json')).toBeNull()
    expect(headSummary('[1]')).toBeNull()
  })
})

describe('toolDisplayName', () => {
  it('shows an MCP tool as server · tool and leaves other names alone', () => {
    expect(toolDisplayName('mcp__navide__plan_update_todo')).toBe('navide · plan_update_todo')
    expect(toolDisplayName('mcp__plugin_docs__search_docs')).toBe('plugin_docs · search_docs')
    expect(toolDisplayName('Edit')).toBe('Edit')
    expect(toolDisplayName('developer__shell')).toBe('developer__shell')
  })
})
