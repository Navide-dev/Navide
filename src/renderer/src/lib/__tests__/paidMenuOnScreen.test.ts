// A menu with a row that spends the user's money is the live thing on screen:
// messages wait and the pane reads as needing the user. The same words in a
// conversation, above an input box, are only text.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { quotaHoldsMessages } from '../claudeLimitMenu'
import { screenShowsPaidMenu } from '../paneAnswerKeys'

const menu = (rows: string[], footer = 'Press enter to confirm or esc to cancel') =>
  ['  What do you want to do?', '', ...rows.map((r, i) => `${i ? ' ' : '›'} ${i + 1}. ${r}`), '', `  ${footer}`].join('\n')

describe('screenShowsPaidMenu', () => {
  it('sees a paid row on the menu at the bottom, wherever the cursor is', () => {
    expect(screenShowsPaidMenu(menu(['Wait', 'Buy more credits']))).toBe(true)
    expect(screenShowsPaidMenu(menu(['Upgrade your plan', 'Not now']))).toBe(true)
  })

  it('is not misled by a row whose words another row repeats', () => {
    expect(screenShowsPaidMenu(menu(['Yes', 'Yes, and buy more credits', 'No']))).toBe(true)
  })

  it('sees one on a menu that draws no cursor', () => {
    expect(screenShowsPaidMenu(menu(['Wait', 'Buy more credits']).replace('›', ' '))).toBe(true)
  })

  it('reads a row a narrow pane wrapped', () => {
    expect(screenShowsPaidMenu('What now?\n❯ 1. Wait\n  2. Yes, switch to usage\n     credits\nEsc to cancel')).toBe(true)
  })

  it.each([
    ['a numbered row marked "↓"', 'What now?\n❯ 1. Wait\n↓ 2. Buy more credits\nEsc to cancel'],
    ['a numbered row marked "↑"', 'You hit your limit\n↑ 2. Upgrade now\n❯ 3. Wait\nEnter to select · Esc to cancel'],
    ['a question over a row marked "↑", with an older list above', '1. Tidy the folder\n\nTurn on extra usage?\n↑ 2. Yes\n❯ 3. Not now\nEnter to select · Esc to cancel'],
    ['the same, with one more row in the older list', '1. Tidy the folder\n2. Wash it\n\nTurn on extra usage?\n↑ 2. Yes\n❯ 3. Not now\nEnter to select · Esc to cancel'],
    ['a row with no number', 'You hit your limit\n❯ Wait\n↓ Upgrade now\nEnter to select · Esc to cancel'],
  ])('sees one with more rows out of view: %s', (_name, screen) => {
    expect(screenShowsPaidMenu(screen)).toBe(true)
  })

  it.each([['Update now', 'Skip'], ['升級套件', '先不要'], ['升級版本', '先不要'], ['Upgrade packages', 'Skip']])(
    'leaves a menu of %j / %j alone', (...rows) => expect(screenShowsPaidMenu(menu(rows))).toBe(false))

  it('reads a plain Yes with the question right above it', () => {
    const ask = (question: string) => `⏺ Done.\n\n  ${question}\n\n  ❯ 1. Yes\n    2. No\n\n  Enter to confirm · Esc to cancel`
    expect(screenShowsPaidMenu(ask('Turn on extra usage?'))).toBe(true)
    expect(screenShowsPaidMenu(ask('Do you want to proceed?'))).toBe(false)
  })

  it('reads a menu with no numbers', () => {
    const ask = (rows: string) => `  You have reached your usage limit.\n\n${rows}\n\n  ↑/↓ to move · Enter to select`
    expect(screenShowsPaidMenu(ask('  → Wait for the reset\n    Turn on extra usage'))).toBe(true)
    expect(screenShowsPaidMenu(ask('  ❯ Buy more credits\n    Not now'))).toBe(true)
    expect(screenShowsPaidMenu(ask('  │ ❯ Upgrade now │\n  │   Not now     │'))).toBe(true)
    expect(screenShowsPaidMenu(ask('  → Wait for the reset\n    Use another model'))).toBe(false)
    // The question right on top of the rows, and rows no less indented than it.
    expect(screenShowsPaidMenu('  Turn on extra usage?\n  ❯ Yes\n    No\n  Enter to select')).toBe(true)
    expect(screenShowsPaidMenu('  Do you want to proceed?\n  ❯ Yes\n    No\n  Enter to select')).toBe(false)
  })

  describe("Antigravity's quota menu, as it draws it", () => {
    const rule = '─'.repeat(40)
    const status = '                                        auto · Gemini Neon · high'
    const heading = [
      "⚠ You've reached your Google AI Pro quota limit. Resets 7:30 PM.",
      'You can upgrade to a Google AI Ultra plan to receive higher rate limits.', rule, '>', rule,
      'Antigravity CLI  quota limit reached', 'Quota limit reached  (Google AI Pro)', '',
    ]
    const rows = [
      '> Upgrade to AI Ultra', '  You can upgrade to a Google AI Ultra plan to receive higher rate limits.',
      '  Add AI credits', '  Purchase top-up credits in your browser',
      '  Switch model', '  Continue with another available model (/model)', '  Not now', '  Wait until quota resets 7:30 PM',
    ]
    const keys = 'Keyboard: ↑/↓ Navigate  enter Select  esc Close'
    const drawn = (list: string[], below: string[]) => [...heading, ...list, '', keys, ...below].join('\n')

    it.each([
      ['its status line', ['', status, '']], ['nothing', []], ['a token count', ['  ↑ 2k tokens']],
      ['a model line and a mode line', ['  Gemini Neon · high', '  auto-accept on (shift+tab)']],
      ['a plugin that says something', ['', '• tickets: 3 new', '→ main', status]],
    ])('is one with %s below it', (_what, below) => {
      expect(screenShowsPaidMenu(drawn(rows, below))).toBe(true)
      expect(quotaHoldsMessages({ agentKey: 'antigravity', screen: drawn(rows, below) })).toBe(true)
    })

    it('is one wherever the cursor is, and with a blank line between its rows', () => {
      const onLast = rows.map((r, i) => (i === 0 ? r.replace('>', ' ') : i === 6 ? r.replace(' ', '>') : r))
      expect(screenShowsPaidMenu(drawn(onLast, ['', status]))).toBe(true)
      const apart = ['  Add AI credits', '', '  Switch model', '', '> Not now']
      expect(screenShowsPaidMenu(drawn(apart, ['', status]))).toBe(true)
    })

    it('is one below a line that names keys, and with a row that does', () => {
      for (const cursor of ['⟩', '→', '▶']) {
        const under = ['> Pick', '  Another', 'Press Enter to continue', `${cursor} 1. Add AI credits`, '  2. Not now', '↑↓ to pick'].join('\n')
        expect(screenShowsPaidMenu(under), cursor).toBe(true)
      }
      const named = ['> Add AI credits', '  Press Enter to open your browser', '  Not now']
      expect(screenShowsPaidMenu(drawn(named, ['', status]))).toBe(true)
      expect(screenShowsPaidMenu(drawn(['> Not now', '  Add AI credits: press Enter to open'], ['', status]))).toBe(true)
    })

    it('is one however many status lines there are, and with a rule on top of them', () => {
      const many = Array.from({ length: 9 }, (_, i) => `plugin ${i}: ready`)
      expect(screenShowsPaidMenu(drawn(rows, many))).toBe(true)
      expect(screenShowsPaidMenu(drawn(rows, ['', rule, status]))).toBe(true)
      expect(screenShowsPaidMenu(drawn(rows, [rule, ...many]))).toBe(true)
    })

    it('is one with two long notices below it', () => {
      const notices = ['✗ Auto-update failed. Try again from the terminal later on.', '⚠ The tickets server did not answer, so its tools are not there.']
      expect(screenShowsPaidMenu(drawn(rows, notices))).toBe(true)
      expect(screenShowsPaidMenu(drawn(rows, ['', status, '', ...notices]))).toBe(true)
      expect(screenShowsPaidMenu(['Pick a model', '', '> Gemini Neon', '  Gemini Argon', '', keys, ...notices].join('\n'))).toBe(false)
    })

    it('is over once a text goes on below it', () => {
      const text = ['The plan covers this repository and the two next to it.', 'Nothing else was changed, and the tests still pass here.', 'I can go on with the second part now if that suits you',
        'or wait until the review of the first one has come back.', 'Say which one you would like me to start with', 'and I will write it up before touching any file.']
      expect(screenShowsPaidMenu(drawn(rows, text))).toBe(false)
      // A few lines can be notices: under a cursor the menu is still up.
      expect(screenShowsPaidMenu(drawn(rows, ['', status, ...text.slice(0, 2)]))).toBe(true)
      expect(screenShowsPaidMenu(drawn(rows, ['先把第一部分做完再說，其他檔案都沒有動過。', '測試也都還是通過的，接著要做哪一部分？']))).toBe(true)
      expect(screenShowsPaidMenu(drawn(rows, text.slice(0, 5)))).toBe(true)
      expect(screenShowsPaidMenu(drawn(rows, Array.from({ length: 6 }, (_, i) => `plugin ${i}: ready`)))).toBe(true)
      expect(screenShowsPaidMenu(drawn(rows, ['✗ Auto-update failed. Try again from the terminal.', status]))).toBe(true)
      expect(screenShowsPaidMenu(drawn(rows, Array.from({ length: 11 }, (_, i) => `output ${i}`)))).toBe(false)
    })

    it('is not a list in a text that speaks of keys', () => {
      const list = ['You have two ways:', '  1. Wait', '  2. Add AI credits']
      expect(screenShowsPaidMenu(['1. Wait', '2. Add AI credits', keys, 'That is what it draws.'].join('\n'))).toBe(false)
      for (const says of [
        'Users can press Enter to confirm or Esc to cancel.', 'Note: Users can press Enter to confirm or Esc to cancel.',
        'On the billing page press Enter to confirm', 'Press Enter to confirm. The page then opens in a browser.',
        'Press Enter to confirm the first one and then wait for the page to open in your browser before going on with the rest of this',
      ]) {
        // On the last line nothing tells it from a menu's own: held until more is drawn.
        for (const [now, up] of [[[], true], [['', 'aider> '], false], [['Then the rest goes on as it did before.', '', 'aider> '], false]] as const) {
          expect(screenShowsPaidMenu([...list, '', says, ...now].join('\n')), says).toBe(up)
        }
      }
      const apart = ['One takes a day.', 'The other is at once.', 'Both keep the work.', 'Neither stops a run.', 'Pick either.']
      expect(screenShowsPaidMenu([...list, ...apart, keys].join('\n'))).toBe(false)
      expect(screenShowsPaidMenu([...list, ...apart.slice(0, 2), keys].join('\n'))).toBe(true)
    })

    it.each([
      'You can press Enter to confirm', 'If you agree press Enter to confirm', 'When ready, press Enter to continue',
      'To confirm your choice press Enter', 'Highlight an option and press Enter to select it',
      'Resets in 3h 20m Press Enter to confirm', 'Enter to confirm, Esc to cancel. Learn more: example.com/help',
    ])('is one with no cursor when the screen ends on its keys, put in a sentence: %s', (hint) => {
      const list = ['  1. Wait', '  2. Add AI credits', '', hint]
      expect(screenShowsPaidMenu(list.join('\n'))).toBe(true)
      expect(screenShowsPaidMenu(['❯ go on', '⏺ Working.', '', ...list].join('\n'))).toBe(true)
      expect(screenShowsPaidMenu([keys, '', ...list].join('\n'))).toBe(true)
      expect(screenShowsPaidMenu(['  1. Wait', '  2. Try again', '', hint].join('\n'))).toBe(false)
    })

    it('is one with no cursor whose keys come before a line that mentions some, or end the screen by another name', () => {
      const list = ['  1. Wait', '  2. Add AI credits', '']
      expect(screenShowsPaidMenu([...list, 'Press Enter to confirm', 'You can press Enter to confirm', '  Gemini Neon · high'].join('\n'))).toBe(true)
      expect(screenShowsPaidMenu(['> go on', '⏺ Working.', '', ...list, 'You can press Return to confirm'].join('\n'))).toBe(true)
      expect(screenShowsPaidMenu(['> go on', '', '  1. Wait', '  2. Add AI credits', 'Press Enter to confirm', '', '', '→ Next', '', 'You can press Enter to confirm'].join('\n'))).toBe(true)
    })

    it.each(['To send it, press Enter', 'Then hit Enter and it runs', 'I pressed Esc and it went back'])(
      'is not one in a talk that ends on a key: %s', (says) => {
        const talk = ['❯ go on', '⏺ You can do two things:']
        const paid = ['  1. Wait', '  2. Add AI credits']
        expect(screenShowsPaidMenu([...talk, says].join('\n'))).toBe(false)
        expect(screenShowsPaidMenu([...talk, '  1. Wait', '  2. Try again', '', says].join('\n'))).toBe(false)
        // Too far under the rows to be theirs, or an input box under it.
        expect(screenShowsPaidMenu([...talk, ...paid, 'One.', 'Two.', 'Three.', 'Four.', 'Five.', says].join('\n'))).toBe(false)
        expect(screenShowsPaidMenu([...talk, ...paid, '', says, '', '❯ '].join('\n'))).toBe(false)
      })

    it.each(['esc to interrupt', 'esc interrupt'])('is not one in a talk while the CLI works, under "%s"', (footer) => {
      expect(screenShowsPaidMenu(['→ Read src/a.ts', 'You can:', '  1. Wait', '  2. Add AI credits', '', footer].join('\n'))).toBe(false)
    })

    it('is one with no cursor when a second line of keys follows the first', () => {
      expect(screenShowsPaidMenu(['1. Wait', '2. Add AI credits', 'Press Enter to confirm', 'You can press Enter to confirm'].join('\n'))).toBe(true)
    })

    it.each([['↑/↓ to select, Enter to confirm · 4m 58s'], ['What now?  ↑/↓ to move, Enter to select'], ['Press Enter to continue, ↑↓ to navigate, Esc to cancel'], ['Press Enter to confirm. Esc to cancel.'], ['Use the arrow keys to move, Enter to select'], ['↑/↓ to select · Enter/Space to change · Esc to close']])(
      'is one with its keys put as %s', (hint) => {
        expect(screenShowsPaidMenu(['> Add AI credits', '  Not now', '', hint, '', status].join('\n'))).toBe(true)
        expect(screenShowsPaidMenu(['  1. Wait', '  2. Add AI credits', '', hint, '', status].join('\n'))).toBe(true)
      })

    it.each(['Select an option and press Enter to confirm', 'Once you have picked one, press Enter to confirm it.'])(
      'is one under a cursor, though its keys are put in a sentence: %s', (hint) => {
        for (const list of [['> Add AI credits', '  Not now'], ['  1. Wait', '> 2. Add AI credits']]) {
          expect(screenShowsPaidMenu([...list, '', hint].join('\n'))).toBe(true)
          expect(screenShowsPaidMenu([...list, '', hint, '', status].join('\n'))).toBe(true)
          expect(screenShowsPaidMenu([...list, '', hint, '', '→ auto mode'].join('\n'))).toBe(true)
          // An older menu's keys, still on screen above it, are not its own.
          expect(screenShowsPaidMenu([keys, '', ...list, '', hint, '', status].join('\n'))).toBe(true)
        }
        expect(screenShowsPaidMenu(['  1. Wait', '  2. Add AI credits', '', hint, '', status].join('\n'))).toBe(hint.startsWith('Select'))
      })

    it('reads a screen of any size at once', () => {
      const long = `  1. ${' '.repeat(60_000)}x`
      const from = performance.now()
      expect(screenShowsPaidMenu([...Array.from({ length: 5_000 }, (_, i) => `  ${i + 1}. Model ${i}`), long, long, keys].join('\n'))).toBe(false)
      expect(performance.now() - from).toBeLessThan(1_000)
    })

    it('is one however many rows it has', () => {
      const models = Array.from({ length: 40 }, (_, i) => `  Model ${i}`)
      expect(screenShowsPaidMenu(drawn(['> Add AI credits', ...models], ['', status]))).toBe(true)
      expect(screenShowsPaidMenu(drawn(['  Add AI credits', ...models, '> Not now'], ['', status]))).toBe(true)
      const numbered = Array.from({ length: 40 }, (_, i) => `  ${i + 2}. Model ${i}`)
      expect(screenShowsPaidMenu(drawn(['> 1. Add AI credits', ...numbered], ['', status]))).toBe(true)
      expect(screenShowsPaidMenu(drawn(['> 1. Wait', ...numbered, '  42. Add AI credits'], ['', status]))).toBe(true)
      expect(screenShowsPaidMenu(drawn(['  1. Wait', ...numbered, '> 42. Add AI credits'], ['', status]))).toBe(true)
    })

    it.each([
      ['between a key and what it does', ['  ↑/↓ to move · Enter to', '  select · x']],
      ['before the last key', ['  Press enter', '  to confirm']],
      ['before what Return does', ['  Return', '  to confirm']],
      ['after a down arrow', ['  ↓ moves on, or', '  select it']],
      ['in a box', ['│ Use the arrows, then press Enter │', '│ to select                         │']],
    ])('is one when a narrow pane folds its keys %s', (_where, folded) => {
      const list = ['Quota limit reached', '', '> Add AI credits', '  Not now', '', ...folded]
      expect(screenShowsPaidMenu([...list, '', status].join('\n'))).toBe(true)
      expect(screenShowsPaidMenu(list.join('\n'))).toBe(true)
    })

    it.each(['按 Enter 確認，Esc 取消', '↑↓ 移动 · Enter 选择', 'Enterで決定', 'Enter 키로 선택', 'Entrée/Enter pour confirmer', 'Enter: auswählen', 'Enter — выбрать', 'Enter để chọn'])(
      'is one with its keys in another language: %s', (hint) => {
        expect(screenShowsPaidMenu(['> Add AI credits', '  Not now', '', hint, '', status].join('\n'))).toBe(true)
        expect(screenShowsPaidMenu(['> Gemini Neon', '  Gemini Argon', '', hint, '', status].join('\n'))).toBe(false)
      })

    it.each(['enter Select  esc Close  ? for shortcuts', 'Enter to confirm · ctrl+r history', '↑↓ move · enter select · s send feedback'])(
      'is one whose keys name an input box\'s too: %s', (hint) => {
        for (const list of [['> Add AI credits', '  Not now'], ['  1. Wait', '  2. Add AI credits']]) {
          expect(screenShowsPaidMenu([...list, '', hint].join('\n'))).toBe(true)
          expect(screenShowsPaidMenu([...list, '', hint, '', status].join('\n'))).toBe(true)
        }
      })

    it('is one with numbers and no cursor, whatever was typed above it', () => {
      const list = ['Quota limit reached', '', '  1. Wait', '  2. Add AI credits', '', keys]
      expect(screenShowsPaidMenu([...list, '', status].join('\n'))).toBe(true)
      expect(screenShowsPaidMenu(['❯ go on', '⏺ Working.', '', ...list, '', status].join('\n'))).toBe(true)
      expect(screenShowsPaidMenu(['❯ go on', '⏺ Working.', '', ...list].join('\n'))).toBe(true)
    })

    it('is over once the CLI draws its input box, or goes on, below it', () => {
      const box = [rule, '> ', rule, '? for shortcuts      Gemini Neon · high']
      expect(screenShowsPaidMenu(drawn(rows, box))).toBe(false)
      for (const line of ['› ', '❯ go on', '╭────────────╮', '⏺ Done.', '┃  Ask anything']) {
        expect(screenShowsPaidMenu(drawn(rows, ['', line, status])), line).toBe(false)
      }
    })

    it('is not one when it offers nothing to buy', () => {
      expect(screenShowsPaidMenu(['Pick a model', '', '> Gemini Neon', '  Gemini Argon', '', keys, '', status].join('\n'))).toBe(false)
      expect(screenShowsPaidMenu([`You can add AI credits. ${keys}`, rule, '> ', rule, status].join('\n'))).toBe(false)
    })
  })

  it('does not take text being typed for such a menu', () => {
    expect(screenShowsPaidMenu('────────────\n❯ Buy more credits\n  for the team\n────────────\n  Enter to send')).toBe(false)
    expect(screenShowsPaidMenu('› Buy more credits\n\n  Enter to send')).toBe(false)
    expect(screenShowsPaidMenu('› Buy more credits\n  for the team\n\n  esc to interrupt')).toBe(false)
  })

  it('does not take an input box with no frame for one, however many lines are in it', () => {
    const old = 'Quota limit reached\n\n> Add AI credits\n  Not now\n\n  ↑/↓ Navigate  enter Select\n'
    const typed = '› Buy more credits\n  for the team, then\n  turn on extra usage\n'
    for (const footer of ['  Enter to send', '  ⏎ send   ⇧⏎ newline   ↑ history', '  ? for shortcuts', '  gpt-5.5 high · ~/work']) {
      expect(screenShowsPaidMenu(`${typed}\n${footer}`), footer).toBe(false)
      expect(screenShowsPaidMenu(`${old}\n${typed}\n${footer}`), footer).toBe(false)
      expect(screenShowsPaidMenu(`${old}\n› \n\n${footer}`), footer).toBe(false)
    }
  })

  it('does not take one that has scrolled up for the live one', () => {
    const old = 'Quota limit reached\n\n> Add AI credits\n  Not now\n\n  ↑/↓ Navigate  enter Select\n'
    const more = Array.from({ length: 12 }, (_, i) => `  output ${i}`).join('\n')
    const rule = '─'.repeat(40)
    for (const now of [`⏺ Going on.\n${more}`, `${more}\n${rule}\n❯ \n${rule}`, `${more}\n${rule}\n\n${rule}\n  ~/work`, `${more}\n╭${rule}╮\n│ > │\n╰${rule}╯`]) {
      expect(screenShowsPaidMenu(`${old}${now}`), now).toBe(false)
    }
  })

  it('does not take what was said higher up for the question', () => {
    expect(screenShowsPaidMenu('⏺ You could buy more credits.\n\n  Bash command\n  ls\n  Do you want to proceed?\n  ❯ 1. Yes\n    2. No\n\n  Esc to cancel')).toBe(false)
  })

  it('ignores such a list in a conversation above the input box', () => {
    const talk = '⏺ You have two ways:\n  1. Wait\n  2. Buy more credits\n'
    expect(screenShowsPaidMenu(`${talk}\n────────────\n❯ \n────────────\n  ? for shortcuts`)).toBe(false)
    expect(screenShowsPaidMenu(`${talk}\n› 3 please\n  esc to interrupt`)).toBe(false)
    expect(screenShowsPaidMenu(`${talk}\n✻ Worked for 3s`)).toBe(false)
    expect(screenShowsPaidMenu(`${talk}\n› go on\n\n  enter to submit`)).toBe(false)
    expect(screenShowsPaidMenu(`❯ which ways?\n${talk}  ↑ 2k tokens`)).toBe(false)
  })

  it('is one with no cursor and a token count under its keys', () => {
    expect(screenShowsPaidMenu(`${menu(['Wait', 'Buy more credits']).replace('›', ' ')}\n  ↑ 2k tokens`)).toBe(true)
  })
})

describe('what App does while it is up', () => {
  const app = readFileSync(resolve(__dirname, '../../App.vue'), 'utf8')
  const fn = (name: string) => {
    const at = app.indexOf(`function ${name}(`)
    return app.slice(at, app.indexOf('\n}\n', at))
  }

  it('names it as the reason a message waits, ahead of the awaiting hold', () => {
    const gate = fn('deliveryHoldKey')
    const named = gate.indexOf("if (!onLimitMenu && paidMenuOnScreen(paneId)) return 'paid-menu'")
    expect(named).toBeGreaterThan(-1)
    expect(named).toBeLessThan(gate.indexOf("if (key !== null && key !== 'mid-turn'"))
  })

  it('presses no Enter into it', () => {
    expect(fn('injectText')).toMatch(/const limitMenuUp = [\s\S]{0,900}return paidMenuOnScreen\(paneId\)/)
  })

  it('reads the pane as waiting for the user, and lists it as theirs to handle', () => {
    expect(fn('pollAwaitingPanes')).toContain('screenShowsPaidMenu(paneVisibleScreen(pane.id)) && !limitMenuShown(pane.id)')
    expect(fn('paneRescueInput')).toContain('(screenShowsPaidMenu(screen) && !limitMenuShown(pane.id))')
  })
})
