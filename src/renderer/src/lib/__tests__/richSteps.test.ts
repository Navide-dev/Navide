import { describe, expect, it } from 'vitest'
import { OUTPUT_CLIP_LINES, SUMMARY_MAX_CHARS, clipOutput, firstLine, groupSteps, inputText, stepsSummary, toolSummary } from '../richSteps'
import type { RichStep } from '../richTurns'

describe('groupSteps', () => {
  it('keeps a thinking step as an item of its own, never folded into a tool card', () => {
    const items = groupSteps([
      { kind: 'tool_call', id: 'a', name: 'Bash', input: '{}' },
      { kind: 'thinking', text: 'wait for it' },
      { kind: 'tool_result', id: 'a', output: 'ok' },
    ])
    expect(items.map((i) => i.kind)).toEqual(['tool', 'thinking'])
    expect(items[0]).toMatchObject({ result: { output: 'ok' } })
    expect(items[1]).toMatchObject({ kind: 'thinking', at: 1, step: { text: 'wait for it' } })
  })

  it('folds each result into the card of the call it answers, in order', () => {
    const steps: RichStep[] = [
      { kind: 'image', label: '[Image #1]' },
      { kind: 'text', text: 'Looking.' },
      { kind: 'tool_call', id: 'a', name: 'Bash', input: '{"command":"ls"}' },
      { kind: 'tool_call', id: 'b', name: 'Read', input: '{"file_path":"x"}' },
      { kind: 'tool_result', id: 'b', output: 'B' },
      { kind: 'tool_result', id: 'a', output: 'A', is_error: true },
    ]
    const items = groupSteps(steps)
    expect(items.map((i) => i.kind)).toEqual(['image', 'text', 'tool', 'tool'])
    const [, , a, b] = items as Array<Extract<(typeof items)[number], { kind: 'tool' }>>
    expect([a.call?.name, a.result?.output, a.result?.is_error]).toEqual(['Bash', 'A', true])
    expect([b.call?.name, b.result?.output]).toEqual(['Read', 'B'])
  })

  it('gives a result with no call here a card of its own, and leaves a pending call open', () => {
    const items = groupSteps([
      { kind: 'tool_result', id: 'gone', output: 'orphan' },
      { kind: 'tool_call', id: 'c', name: 'Grep', input: '{}' },
    ])
    expect(items).toHaveLength(2)
    expect(items[0]).toMatchObject({ kind: 'tool', result: { output: 'orphan' } })
    expect(items[0]).not.toHaveProperty('call')
    expect(items[1]).toMatchObject({ kind: 'tool', call: { name: 'Grep' } })
    expect(items[1]).not.toHaveProperty('result')
  })

  it('keeps keys stable as steps are appended', () => {
    const first = groupSteps([{ kind: 'tool_call', id: 'a', name: 'Bash', input: '' }]).map((i) => i.key)
    const later = groupSteps([
      { kind: 'tool_call', id: 'a', name: 'Bash', input: '' },
      { kind: 'tool_result', id: 'a', output: '' },
      { kind: 'text', text: 'done' },
    ]).map((i) => i.key)
    expect(later.slice(0, 1)).toEqual(first)
  })
})

describe('toolSummary', () => {
  it('picks the argument that says what the call does', () => {
    expect(toolSummary('{"description":"list","command":"ls -la"}')).toBe('ls -la')
    expect(toolSummary('{"file_path":"/a/b.ts","limit":3}')).toBe('/a/b.ts')
    expect(toolSummary('{"command":["bash","-lc","git status"]}')).toBe('bash -lc git status')
  })

  it('falls back to any string, then the JSON, then the raw input', () => {
    expect(toolSummary('{"foo":1,"bar":"baz"}')).toBe('baz')
    expect(toolSummary('{"n":1}')).toBe('{"n":1}')
    expect(toolSummary('apply_patch\n*** Begin')).toBe('apply_patch *** Begin')
  })

  it('stays on one capped line', () => {
    const s = toolSummary(JSON.stringify({ command: 'x'.repeat(500) }))
    expect(s.length).toBe(SUMMARY_MAX_CHARS)
    expect(s.endsWith('…')).toBe(true)
  })
})

describe('output', () => {
  it('firstLine skips blank lines', () => {
    expect(firstLine('\n\n  hello\nworld')).toBe('hello')
    expect(firstLine('')).toBe('')
  })

  it('clipOutput cuts long output by lines and says so', () => {
    const long = Array.from({ length: 100 }, (_, i) => `line ${i}`).join('\n')
    const clip = clipOutput(long)
    expect(clip.clipped).toBe(true)
    expect(clip.text.split('\n')).toHaveLength(OUTPUT_CLIP_LINES)
    expect(clipOutput('short')).toEqual({ text: 'short', clipped: false })
  })
})

describe('inputText', () => {
  it('shows a lone multi-line string as itself, anything else as logged', () => {
    expect(inputText('{"input":"*** Begin Patch\\n+x\\n*** End Patch"}')).toBe('*** Begin Patch\n+x\n*** End Patch')
    expect(inputText('{"command":"ls"}')).toBe('{"command":"ls"}')
    expect(inputText('{"a":"x\\ny","b":1}')).toBe('{"a":"x\\ny","b":1}')
    expect(inputText('not json')).toBe('not json')
  })
})

describe('stepsSummary', () => {
  const call = (id: string, name: string, input: unknown): RichStep => ({
    kind: 'tool_call', id, name, input: typeof input === 'string' ? input : JSON.stringify(input),
  })

  it('counts every item, files read and changed once each, and commands run', () => {
    const items = groupSteps([
      { kind: 'text', text: 'Looking.' },
      call('a', 'Read', { file_path: '/a.ts' }),
      { kind: 'tool_result', id: 'a', output: 'A' },
      call('b', 'Read', { file_path: '/a.ts' }),
      call('c', 'read_file', { absolute_path: '/b.ts' }),
      call('d', 'Edit', { file_path: '/a.ts' }),
      call('e', 'write_file', { path: '/c.ts' }),
      call('f', 'Bash', { command: 'ls' }),
      call('g', 'shell', { command: ['ls'] }),
      call('h', 'Bash', { command: 'ls' }),
      call('i', 'Grep', { pattern: 'x' }),
      { kind: 'image', label: '[Image #1]' },
    ])
    expect(stepsSummary(items)).toEqual({ total: 11, read: 2, changed: 2, commands: 3 })
  })

  it('reads the files of a patch, matches names in any case and behind a server prefix', () => {
    const patch = '*** Begin Patch\n*** Update File: src/a.ts\n@@\n*** Add File: src/b.ts\n*** End Patch'
    const items = groupSteps([
      call('a', 'apply_patch', { input: patch }),
      call('b', 'apply_patch', patch),
      call('c', 'developer__shell', { command: 'ls' }),
      call('d', 'VIEW', { path: '/x' }),
    ])
    expect(stepsSummary(items)).toEqual({ total: 4, read: 1, changed: 2, commands: 1 })
  })

  it('counts a call whose file it cannot tell as one file', () => {
    const items = groupSteps([call('a', 'Edit', 'not json'), call('b', 'Edit', {}), call('c', 'Write', { file_path: '/x' })])
    expect(stepsSummary(items)).toEqual({ total: 3, read: 0, changed: 3, commands: 0 })
  })
})
