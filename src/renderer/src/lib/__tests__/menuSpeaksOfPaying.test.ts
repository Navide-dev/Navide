import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { menuSpeaksOfPaying, otherRowsSpeakOfPaying, parseMenuOptions } from '../paneAnswerKeys'

// Made up: how a CLI could word such a menu.
const menu = (question: string, rows: string[], above = ''): string =>
  [above, ` ${question}`, '', ...rows.map((row, i) => ` ${i ? ' ' : '❯'} ${i + 1}. ${row}`), '', ' Enter to confirm · Esc to cancel'].join('\n')
const speaks = (screen: string): boolean => menuSpeaksOfPaying(screen, parseMenuOptions(screen))
const TALK = ' The Pro plan costs $20 a month. Add a card to start your trial.\n'

describe('menuSpeaksOfPaying', () => {
  it.each([
    ['Choose your plan', ['Pro $20/month', 'Max $100/month']],
    ['Choose your plan', ['Pro', 'Max']],
    ['Payment method', ['The one on file', 'Another one']],
    ['Your trial has ended', ['Continue', 'Exit']],
    ['How much do you want to add?', ['$5', '$10']],
    ['Enter payment details', ['Continue', 'Cancel']],
    ['Add a card', ['Continue', 'Not now']],
    ['Start your Max trial?', ['Yes', 'No']],
    ['Buy more for this month?', ['Go ahead', 'Not now']],
    ['請選擇付款方式', ['卡片', '其他']],
    ['What next?', ['Add a new credit card', 'Exit']],
  ])('%s %j', (question, rows) => {
    expect(speaks(menu(question, rows))).toBe(true)
  })

  it.each([
    ['a price under a row', ' Pick one\n\n ❯ 1. Pro\n      $20 a month\n   2. Max\n      $100 a month\n\n Enter to confirm'],
    ['a price under the last row', ' Pick one\n\n ❯ 1. Free\n   2. Max\n      $100 a month\n\n Enter to confirm'],
    ['a question a narrow pane wrapped', ' Choose\n your plan\n\n ❯ 1. Pro\n   2. Max\n\n Enter to confirm'],
    ['a title over a rule and a blank line', `${'─'.repeat(30)}\n Your trial has ended\n\n What now?\n\n ❯ 1. Continue\n   2. Exit\n\n Enter to confirm`],
    ['a box', '╭──────────────────╮\n│ Add a card       │\n│                  │\n│ Go on?           │\n│ ❯ 1. Continue    │\n│   2. Exit        │\n╰──────────────────╯'],
  ])('%s', (_name, screen) => {
    expect(speaks(screen)).toBe(true)
  })

  it('a row is found by the whole of it, not by its words further down', () => {
    expect(speaks(`${menu('Choose your plan', ['Pro', 'Max'])}\n Profile: work`)).toBe(true)
  })

  it('an approval box counts as one only when it asks for a tool', () => {
    const rows = ['Yes', 'No']
    const asks = (question: string): boolean => menuSpeaksOfPaying(menu(question, rows), rows, true)
    expect(asks('Start your Max trial?')).toBe(true)
    expect(asks('Do you want to make this edit to payment.ts?')).toBe(false)
    expect(asks('npm run buy\n Do you want to proceed?')).toBe(false)
    expect(asks('Do you want to proceed with the purchase?')).toBe(true)
    expect(asks('Charge $20 to your card?')).toBe(true)
    expect(asks('是否要購買？')).toBe(true)
    expect(asks('Do you want to run brew upgrade?')).toBe(false)
    expect(asks('Would you like to run the following command?\n\n $ git checkout main')).toBe(false)
    expect(asks('Would you like to make the following edits?\n\n Reason: the payment page')).toBe(false)
  })

  it.each([
    [['Yes, $20/month', 'No'], true],
    [['Yes, pay now', 'No'], true],
    [['Yes', 'No, keep my subscription'], true],
    [['Yes', "Yes, and don't ask again for npm run payment commands in /Users/me/project", 'No'], false],
    [['Yes, proceed (y)', "Yes, and don't ask again for commands that start with `node payment --charge` (p)", 'No'], false],
    [['Yes', 'Yes, and don’t ask again for: awk $1', 'No'], false],
    [['Yes', 'Yes, and always allow access to payment from this project', 'No'], false],
    [['Yes', 'Yes, from /srv/billing payment', 'No'], false],
  ])('the rows of an approval: %j', (rows, paid) => {
    for (const question of ['Do you want to proceed?', 'Would you like to run the following command?\n\n $ ls']) {
      const screen = menu(question, rows)
      expect(parseMenuOptions(screen)).toEqual(rows)
      expect(menuSpeaksOfPaying(screen, rows, true)).toBe(paid)
    }
  })

  // Recorded, with another command put in: it is asked about over the command, or not at all.
  it.each([
    ['muse-1.4.28-approval.txt', 'echo navide-probe > {{TMP}}/muse-probe.txt', 'Allow this stage once (y)'],
    ['mcode-0.4.12-approval.composed.txt', 'echo navide-probe > /tmp/navide-probe.txt', 'Allow for this conversation'],
    ['hermes-1.0.3-classic-approval.txt', 'rm -rf build', 'Allow once'],
  ])('a recorded approval is no menu to pay on, whatever its command: %s', (file, was, first) => {
    const box = readFileSync(resolve(process.cwd(), 'src/renderer/src/lib/__tests__/fixtures', file), 'utf8')
    for (const command of ["awk '{print $1}'", 'git add payment.ts', 'git checkout trial', 'cat billing.py']) {
      const screen = box.replaceAll(was, command)
      expect(screen).toContain(command)
      const rows = parseMenuOptions(screen)
      expect(rows[0]).toBe(first)
      expect(menuSpeaksOfPaying(screen, rows, true), command).toBe(false)
    }
  })

  it.each([
    ['a talk of money above it', menu('Pick a theme', ['Dark', 'Light'], TALK)],
    ['the resume menu', menu('This session is 3h old and 354.4k tokens. Resuming the full session uses a lot of your usage limits.', ['Resume from summary (recommended)', 'Resume full session as-is'], TALK)],
    ['a talk above a rule', menu('Pick a theme', ['Dark', 'Light'], `${TALK}${'─'.repeat(30)}`)],
    ['the cost a status line tells', `${menu('Pick a theme', ['Dark', 'Light'])}\n ctx 40% · $1.23`],
    ['the cost right under the rows', ' Pick a theme\n\n ❯ 1. Dark\n   2. Light\n ctx 40% · $1.23'],
    ['a plan of work', menu('Ready to code? Here is the plan', ['Yes, go on', 'No, keep planning'])],
    ['no rows', ' Payment details:'],
  ])('not %s', (_name, screen) => {
    expect(speaks(screen)).toBe(false)
  })

  it.each([
    ['a plain one', ' What now?\n\n › 1. Buy more credits\n     $20 each\n   2. Wait\n\n Enter to confirm · $1.23', false],
    ['a price in it', ' What now?\n\n › 1. Buy more credits\n   2. Pro, $20 a month\n\n Enter to confirm', true],
    ['a price under it', ' What now?\n\n › 1. Buy more credits\n   2. Pro\n      $20 a month\n   3. Wait\n\n Enter to confirm', true],
    ['a price under one another row begins with', ' What now?\n\n › 1. Buy more credits\n   2. Pro\n      $20 a month\n   3. Project settings\n\n Enter to confirm', true],
    ['a question that asks to pay', menu('Do you want to proceed with the purchase?', ['Yes', 'Buy more credits', 'No']), true],
    ['such a question a narrow pane wrapped', menu('Do you want to purchase\n more for this month?', ['Yes', 'Buy more credits', 'No']), true],
    ['a trial asked about', menu('Start your Max trial?', ['Yes', 'Buy more credits', 'No']), true],
    ['a sum with a point in it', menu(`Charge ${'$'}20.50 to your card?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a point later in the question', menu('Purchase the 9.99 pack?', ['Yes', 'Buy more credits', 'No']), true],
    ['a name with a point in it', menu('Buy more on example.com now?', ['Yes', 'Buy more credits', 'No']), true],
    ['a question before the one that asks', menu('Out of time? Purchase more?', ['Yes', 'Buy more credits', 'No']), true],
    ['a price said before the question', menu(`This costs ${'$'}20.50. Proceed?`, ['Yes', 'Buy more credits', 'No']), true],
    ['keys named after the question', menu(`Do you want to purchase? (y/n)`, ['Yes', 'Buy more credits', 'No']), true],
    ['a line between the question and the rows', menu(`Do you want to purchase it?\n\n Select an option:`, ['Yes', 'Buy more credits', 'No']), true],
    ['a rule between the question and the rows', menu(`Do you want to purchase it?\n ──────────────────`, ['Yes', 'Buy more credits', 'No']), true],
    ['a point that shortens a name', menu(`Buy the pack from Example Inc. now?`, ['Yes', 'Buy more credits', 'No']), true],
    ['an upgrade asked about', menu(`Upgrade now?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a price after letters', menu(`NT${'$'}300 要升級嗎？`, ['Yes', 'Buy more credits', 'No']), true],
    ['a price in words of its own', menu(`300 元，要繼續嗎？`, ['Yes', 'Buy more credits', 'No']), true],
    ['a card to be charged', menu(`Your card will be charged. Continue? It is charged once, ok?`, ['Yes', 'Buy more credits', 'No']), true],
    ['funds to add', menu(`Add funds to go on?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a file name before the question', menu(`Read notes.md about v2.1. What now?`, ['Wait', 'Buy more credits']), false],
    ['an address before the question', menu(`See example.com/buy for more. What now?`, ['Wait', 'Buy more credits']), false],
    ['a version before the question', menu(`Version 2.1.339 is out. What do you want to do?`, ['Wait', 'Buy more credits']), false],
    ['an address that asks nothing', menu(`Buy more at https://example.com/a?b=1 any time.\n\n What do you want to do?`, ['Wait', 'Buy more credits']), false],
    ['a line right under the question', menu(`Purchase more?\n Your card on file is used.`, ['Yes', 'Buy more credits', 'No']), true],
    ['a line further under the question', menu(`Purchase more?\n\n Your card on file is used.`, ['Yes', 'Buy more credits', 'No']), true],
    ['a currency with its country', menu(`Continue for US${'$'}20?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a wide yen sign', menu(`￥600、続けますか？`, ['Yes', 'Buy more credits', 'No']), true],
    ['a currency in letters', menu(`Continue for 20 USD?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a trial in Chinese', menu(`要開始試用嗎？`, ['Yes', 'Buy more credits', 'No']), true],
    ['a purchase in Japanese', menu(`購入しますか？`, ['Yes', 'Buy more credits', 'No']), true],
    ['a payment in Korean', menu(`결제하시겠습니까?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a country with points', menu(`Pay in U.S. dollars?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a name with a mark in it', menu(`Buy Yahoo! credits now?`, ['Yes', 'Buy more credits', 'No']), true],
    ['being charged', menu(`Do you agree to be charged?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a price in the part before the question', menu(`This costs ${'$'}20.50.\n\n Proceed?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a price in the part after the question', menu(`Proceed?\n\n Total: ${'$'}20.50`, ['Yes', 'Buy more credits', 'No']), true],
    ['a charge told right before the question', menu(`Your card will be charged now. Continue?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a charge told in the part before', menu(`Your card will be charged now.\n\n Continue?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a charge to come', menu(`We will charge your card.\n\n Continue?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a question in brackets', menu(`[Purchase more?]`, ['Yes', 'Buy more credits', 'No']), true],
    ['a question in bold', menu(`**Purchase more?**`, ['Yes', 'Buy more credits', 'No']), true],
    ['credits by their number', menu(`Add 500 credits?`, ['Yes', 'Buy more credits', 'No']), true],
    ['more credits by their number', menu(`Add 1,000 more credits?`, ['Yes', 'Buy more credits', 'No']), true],
    ['a price in the part before an open question', menu(`You used ${'$'}20 of extra usage.\n\n What do you want to do?`, ['Wait', 'Buy more credits']), false],
    ['the same in Chinese', menu(`已用 ${'$'}20。\n\n 接下來要怎麼做？`, ['Wait', 'Buy more credits']), false],
    ['files by their number', menu(`Add 3 files?`, ['Wait', 'Buy more credits']), false],
    ['a question on paying before another one', menu('Did you pay? What do you want to do?', ['Wait', 'Buy more credits']), false],
    ['another question after a word on paying', menu('Your trial has ended.\n What do you want to do?', ['Wait', 'Buy more credits']), false],
    ['a talk of money above the question', menu('What now?', ['Wait', 'Buy more credits'], TALK), false],
  ])('beside a row known to be paid: %s', (_name, screen, speaks) => {
    expect(otherRowsSpeakOfPaying(screen, parseMenuOptions(screen))).toBe(speaks)
  })

  it('reads the question when the first row is not found on the screen', () => {
    const screen = menu('Do you want to purchase it?', ['Yes', 'Buy more credits', 'No'])
    expect(otherRowsSpeakOfPaying(screen, ['Yes, and it is folded', 'Buy more credits', 'No'])).toBe(true)
    expect(otherRowsSpeakOfPaying(screen, ['Yes, and it is folded', 'Buy it all', 'Not now'])).toBe(true)
  })
})
