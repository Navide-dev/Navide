import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { answeredWhileAwaiting, awaitingMenuMark, menuChangeToReport, PANE_MENU_REPORT_GAP_MS } from '../awaitingMenuMark'

const page = (question: string, rows: string[], cursor = 0, foot = 'Enter to select · ↑/↓ to navigate · Esc to cancel'): string =>
  [question, '', ...rows.map((row, i) => `${i === cursor ? '❯' : ' '} ${i + 1}. ${row}`), '', foot].join('\n')

describe('awaitingMenuMark', () => {
  it('is the same wherever the cursor is', () => {
    expect(awaitingMenuMark(page('Which test suite?', ['Unit', 'End to end'], 1))).toBe(
      awaitingMenuMark(page('Which test suite?', ['Unit', 'End to end'], 0)),
    )
  })

  it('is the same while the auto-answer countdown runs', () => {
    const at = (left: string): string => page('Run it?', ['Yes', 'No'], 0, `Will automatically deny this request in ${left}`)
    expect(awaitingMenuMark(at('1:19'))).toBe(awaitingMenuMark(at('0:42')))
  })

  it('changes with the question and with the options', () => {
    const first = awaitingMenuMark(page('Which test suite?', ['Unit', 'End to end']))
    expect(awaitingMenuMark(page('And which browser?', ['Unit', 'End to end']))).not.toBe(first)
    expect(awaitingMenuMark(page('Which test suite?', ['Chrome', 'Firefox']))).not.toBe(first)
  })

  it('is the same while what is under the menu repaints', () => {
    const under = (line: string): string => `${page('Which test suite?', ['Unit', 'End to end'])}\n\n${line}`
    expect(awaitingMenuMark(under('opus · 41% used · 13:24:07'))).toBe(awaitingMenuMark(under('opus · 42% used · 13:24:09')))
    expect(awaitingMenuMark(under('opus · 41% used · 13:24:07'))).toBe(awaitingMenuMark(page('Which test suite?', ['Unit', 'End to end'])))
  })

  it('tells two boxes apart that differ only high up, with the same rows and the same lines above them', () => {
    const box = (command: string): string => [
      '─'.repeat(60),
      ' Bash command',
      '',
      `   ${command}`,
      '   && pnpm build',
      '   && pnpm test:run',
      '   && git status',
      '   Runs the checks',
      '',
      ' Do you want to proceed?',
      ' ❯ 1. Yes',
      "   2. Yes, and don't ask again",
      '   3. No',
      '',
      ' Esc to cancel',
    ].join('\n')
    expect(awaitingMenuMark(box('cd /tmp/one'))).not.toBe(awaitingMenuMark(box('cd /tmp/two')))
    expect(awaitingMenuMark(box('cd /tmp/one'))).toBe(awaitingMenuMark(box('cd /tmp/one')))
  })

  it('finds the rows by their numbers, not by words other lines also say', () => {
    const under = (clock: string): string => `${page('Proceed?', ['Yes', 'Yes, always', 'No'])}\n${clock}\nYes to all is off`
    expect(awaitingMenuMark(under('13:24:07'))).toBe(awaitingMenuMark(under('13:24:09')))
  })

  it('does not take what stands above the box for the box', () => {
    const below = (above: string): string => `${above}\n${'─'.repeat(60)}\n${page('Proceed?', ['Yes', 'No'])}`
    expect(awaitingMenuMark(below('⏺ one thing'))).toBe(awaitingMenuMark(below('⏺ another')))
  })

  it('is empty for a screen with no options, and never the text itself', () => {
    expect(awaitingMenuMark('  \n\n')).toBe('')
    expect(awaitingMenuMark('What should the branch be called?\n\n> ')).toBe('')
    expect(awaitingMenuMark(page('Which test suite?', ['Unit']))).toMatch(/^[0-9a-f]{1,8}$/)
  })
})

describe('the busy report tells the backend of another menu', () => {
  const APP = readFileSync(resolve(__dirname, '../../App.vue'), 'utf8')
  const report = APP.slice(APP.indexOf('function reportPaneBusy('), APP.indexOf('function syncPaneBusy('))

  it('marks the screen the awaiting poll already read, not a second read', () => {
    expect(APP).toMatch(/const screen = ref\.readScreenTail\(AWAITING_SCREEN_LINES\) as unknown as string\n\s*paneAwaitingScreen\.set\(pane\.id, screen\)/)
    expect(report).toMatch(/awaitingMenuMark\(paneAwaitingScreen\.get\(paneId\) \?\? ''\)/)
    expect(report).not.toMatch(/readScreenTail|paneAnswerScreen/)
  })

  it('forgets a pane with it, where the busy report is forgotten', () => {
    expect(APP).toMatch(/paneBusyReported\.delete\(paneId\)\n\s*paneMenuReported\.delete\(paneId\)\n\s*paneAwaitingScreen\.delete\(paneId\)\n/)
  })

  it('says so only with the status unchanged, when menuChangeToReport allows', () => {
    expect(report).toMatch(/const menuChanged = sameReport && status === 'awaiting' && \(menuChangeToReport\(seen, menu, now\) \|\| answeredWhileAwaiting\(seen, keyAt, now\)\)/)
    expect(report).toMatch(/const keyAt = Math\.max\(\(paneRefs\[paneId\]\?\.lastUserKeyAt as number \| undefined\) \?\? 0, \(paneRefs\[paneId\]\?\.lastAnswerKeysAt as number \| undefined\) \?\? 0\)/)
    expect(readFileSync(resolve(__dirname, '../../components/TerminalPane.vue'), 'utf8')).toMatch(/\n  lastAnswerKeysAt: terminal\.lastAnswerKeysAt,\n/)
    expect(report).toMatch(/paneMenuReported\.set\(paneId, \{ mark: menu, at: now \}\)/)
    expect(report).toMatch(/menu_changed: true/)
    // The mark last reported is replaced only by a report.
    expect(report.match(/paneMenuReported\.set\(/g)).toHaveLength(1)
    expect(report).not.toMatch(/seen\.mark = /)
  })
})

describe('menuChangeToReport', () => {
  const seen = { mark: 'a1', at: 10_000 }

  it('tells of another menu at most once in two seconds for a pane', () => {
    expect(PANE_MENU_REPORT_GAP_MS).toBe(2000)
    expect(menuChangeToReport(seen, 'b2', 10_000 + 1000)).toBe(false)
    expect(menuChangeToReport(seen, 'b2', 10_000 + 1999)).toBe(false)
    expect(menuChangeToReport(seen, 'b2', 10_000 + 2000)).toBe(true)
    // Told at 12 s: the menu after that one waits its two seconds too.
    expect(menuChangeToReport({ mark: 'b2', at: 12_000 }, 'c3', 13_000)).toBe(false)
  })

  it('has nothing to tell of the same menu, an unread one, or a pane never reported', () => {
    expect(menuChangeToReport(seen, 'a1', 60_000)).toBe(false)
    expect(menuChangeToReport(seen, '', 60_000)).toBe(false)
    expect(menuChangeToReport(undefined, 'a1', 60_000)).toBe(false)
  })

  it('tells of the first menu read of a pane reported before one could be', () => {
    // Its first box may have been answered at the keyboard in that time.
    expect(menuChangeToReport({ mark: '', at: 10_000 }, 'a1', 11_000)).toBe(false)
    expect(menuChangeToReport({ mark: '', at: 10_000 }, 'a1', 12_000)).toBe(true)
  })
})

describe('answeredWhileAwaiting', () => {
  const seen = { mark: 'a1', at: 10_000 }

  it('tells once of a pane that keys reached and is awaiting two seconds on', () => {
    expect(answeredWhileAwaiting(seen, 15_000, 16_000)).toBe(false)
    expect(answeredWhileAwaiting(seen, 15_000, 16_999)).toBe(false)
    expect(answeredWhileAwaiting(seen, 15_000, 17_000)).toBe(true)
    // Told at 17 s, the same keys are behind that report.
    expect(answeredWhileAwaiting({ mark: 'a1', at: 17_000 }, 15_000, 60_000)).toBe(false)
  })

  it('waits for the keys to stop: each one starts the two seconds again', () => {
    expect(answeredWhileAwaiting(seen, 16_500, 17_000)).toBe(false)
    expect(answeredWhileAwaiting(seen, 16_500, 18_500)).toBe(true)
  })

  it('has nothing to tell of a pane no key reached since its report, or never reported', () => {
    expect(answeredWhileAwaiting(seen, 0, 60_000)).toBe(false)
    expect(answeredWhileAwaiting(seen, 9_000, 60_000)).toBe(false)
    expect(answeredWhileAwaiting(undefined, 15_000, 60_000)).toBe(false)
  })
})
