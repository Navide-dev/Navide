import { describe, expect, it } from 'vitest'
import { callCommand, commandCardRows, commandHintKeys, cursorRuns, runningOutputLines, screenCardRows } from '../richLiveScreen'

const RULE = '─'.repeat(30)

describe('callCommand', () => {
  it('reads a shell call\'s command, as a string or an argv list, and nothing for other calls', () => {
    expect(callCommand({ command: 'pnpm test', description: 'x' })).toBe('pnpm test')
    expect(callCommand({ cmd: ['bash', '-lc', 'make'] })).toBe('bash -lc make')
    expect(callCommand({ file_path: '/a.ts' })).toBe('')
    expect(callCommand(null)).toBe('')
    expect(callCommand('{\n  "command": "ls -la"\n}')).toBe('ls -la')
    expect(callCommand('{"command": "cut off')).toBe('')
  })
})

describe('runningOutputLines', () => {
  it('reads the lines under the command up to the spinner and input box, without the CLI\'s marks', () => {
    const screen = [
      '⏺ Bash(pnpm vitest run src/cart)',
      '  ⎿  RUN  v3.2.4',
      '     ✓ src/cart/total.test.ts (6 tests)',
      '     ✓ src/cart/tax.test.ts (3 tests)',
      '     Running…',
      '',
      '✻ Running tests… (14s · esc to interrupt)',
      '',
      RULE, '> ', RULE,
    ].join('\n')
    expect(runningOutputLines(screen, 'pnpm vitest run src/cart', 5).map((l) => l.trim())).toEqual([
      'RUN  v3.2.4',
      '✓ src/cart/total.test.ts (6 tests)',
      '✓ src/cart/tax.test.ts (3 tests)',
    ])
  })

  it('keeps only the latest lines', () => {
    const screen = ['• Running make', ...Array.from({ length: 9 }, (_, i) => `  └ line ${i}`)].join('\n')
    expect(runningOutputLines(screen, 'make', 3)).toEqual(['line 6', 'line 7', 'line 8'])
  })

  it('shows nothing when the command is not on the screen or nothing under it reads as output', () => {
    expect(runningOutputLines('⏺ Thinking about it', 'pnpm test', 5)).toEqual([])
    expect(runningOutputLines(['⏺ Bash(pnpm test)', '  ⎿  Running…', '⏺ Next'].join('\n'), 'pnpm test', 5)).toEqual([])
  })

  it('never takes the CLI\'s input box for the command\'s row', () => {
    expect(runningOutputLines([RULE, '> pnpm test', RULE, '  ? for shortcuts'].join('\n'), 'pnpm test', 5)).toEqual([])
  })
})

describe('commandCardRows / commandHintKeys', () => {
  const row = (text: string, screenRow: number) => ({ runs: [{ text, style: '' }], aligned: false, text, screenRow, cut: 0 })
  const rows = [row('before', 0), row('⏺ Bash(pnpm test)', 1), row('  ✓ a', 2), row('✻ Running… (esc to interrupt)', 3), row('  ctrl+b to run in background', 4)]

  it('keeps the rows from the last one that shows the command', () => {
    expect(commandCardRows(rows, 'pnpm test').map((r) => r.screenRow)).toEqual([1, 2, 3, 4])
  })

  it('keeps every row when the command is not on screen', () => {
    expect(commandCardRows(rows, 'make build')).toHaveLength(5)
  })

  it('offers the keys the CLI names, and ⌃C always', () => {
    expect(commandHintKeys(rows).map((k) => k.key)).toEqual(['esc', 'ctrl-b', 'ctrl-c'])
    expect(commandHintKeys([row('working', 0)]).map((k) => k.data)).toEqual(['\x03'])
  })
})

describe('a taken-over command as a small terminal', () => {
  const styled = (lines: string[]) => lines.map((text) => ({ runs: text ? [{ text, style: '' }] : [] }))

  it('keeps what is typed into the CLI\'s input line, without its frame or hints', () => {
    const rows = styled(['⏺ Bash(make)', '  building', '', RULE, '> yes', RULE, '  ? for shortcuts'])
    expect(screenCardRows(rows).map((r) => r.text)).toEqual(['⏺ Bash(make)', '  building'])
    expect(screenCardRows(rows, { keepInput: true }).map((r) => r.text)).toEqual(['⏺ Bash(make)', '  building', '', '> yes'])
  })

  it('splits out the cursor cell, wide characters counted as two, and past the end as a space', () => {
    const row = { runs: [{ text: '> 好a', style: 'color:red' }], aligned: false, text: '> 好a', screenRow: 0, cut: 0 }
    expect(cursorRuns(row, 4)).toEqual([{ text: '> 好', style: 'color:red' }, { text: 'a', style: 'color:red', cursor: true }])
    expect(cursorRuns(row, 7).slice(-2)).toEqual([{ text: '  ', style: '' }, { text: ' ', style: '', cursor: true }])
  })
})
