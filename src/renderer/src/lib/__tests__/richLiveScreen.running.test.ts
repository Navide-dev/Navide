import { describe, expect, it } from 'vitest'
import { callCommand, runningOutputLines } from '../richLiveScreen'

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
