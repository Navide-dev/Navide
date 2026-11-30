// @vitest-environment happy-dom
//
// 0.2.51 Windows VM (RC 63845887a, arm64): a claude pane printed
// "● Login reached its time limit · Please run /login" and no Login expired
// badge lit; the same RC lit it on macOS. ConPTY does not forward what the CLI
// wrote. It repaints only the cells that differ from its previous frame and
// steps over the rest with a cursor move, so a letter that sat in the same
// column of the row before ("s" of the spinner's "7s") never reaches the PTY
// stream. The bytes below are that repaint: CRLF row ends, hidden cursor,
// erase-to-end, and the skipped cells as `ESC[C`. The real xterm still draws
// every letter, so the watcher reads the screen as well as the stream.
import { describe, expect, it } from 'vitest'
import { Terminal } from '@xterm/xterm'

import { countLoginExpired, matchLoginExpired } from '../cliLoginExpired'
import { stripAnsi } from '../../platform/terminal/lib/buffer'
import { serializeVisibleScreen } from '../../platform/terminal/composables/useTerminal'

function write(term: Terminal, data: string): Promise<void> {
  return new Promise((resolve) => term.write(data, resolve))
}

// The turn running: the prompt, then the spinner on row 3.
const SPINNER_FRAME =
  '\x1b[?25l\x1b[1;1H❯ exp-3fa1c9 reply now\x1b[K\r\n\x1b[K\r\n' +
  '✻ Brewing… (7s · esc to interrupt)\x1b[K\r\n\x1b[K\r\n\x1b[?25h'
// The reply lands on row 3. Columns 1 (" ") and 18 ("s") hold the same
// character as the spinner did, so ConPTY skips them.
const REPLY_FRAME =
  '\x1b[?25l\x1b[3;1H●\x1b[CLogin reached it\x1b[C time limit · Please run /login\x1b[K\r\n' +
  '\x1b[K\r\n✻ Brewed for 7s · done 6:47 PM\x1b[K\r\n\x1b[?25h'
// A later repaint that adds nothing: only the footer row is redrawn.
const FOOTER_FRAME = '\x1b[?25l\x1b[8;1H  ⏵⏵ bypass permissions on (shift+tab to cycle)\x1b[K\x1b[?25h'

describe('a dead claude login read through Windows ConPTY', () => {
  it('loses a letter in the PTY stream, so the stream alone cannot see it', () => {
    const clean = stripAnsi(SPINNER_FRAME + REPLY_FRAME)
    expect(clean).toContain('Login reached it time limit · Please run /login')
    expect(matchLoginExpired('claude', clean)).toBe(false)
  })

  it('is whole on the rendered screen, once', async () => {
    const term = new Terminal({ cols: 80, rows: 8, allowProposedApi: true })
    await write(term, SPINNER_FRAME)
    expect(countLoginExpired('claude', serializeVisibleScreen(term))).toBe(0)
    await write(term, REPLY_FRAME)
    expect(serializeVisibleScreen(term)).toContain('● Login reached its time limit · Please run /login')
    expect(countLoginExpired('claude', serializeVisibleScreen(term))).toBe(1)
    // A repaint that adds no message does not raise the count again.
    await write(term, FOOTER_FRAME)
    expect(countLoginExpired('claude', serializeVisibleScreen(term))).toBe(1)
  })

  it('counts each message on the screen, wrapped or not, and nothing for other CLIs', () => {
    const screen = [
      '● Login reached its time limit · Please run',
      '/login',
      '● OAuth token revoked · Please run /login',
      'ordinary text mentioning /login',
    ].join('\n')
    expect(countLoginExpired('claude', screen)).toBe(2)
    expect(countLoginExpired('codex', screen)).toBe(0)
  })
})
