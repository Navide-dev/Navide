import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { boxHolds, boxMayHold, boxTakesEnter, endsOnPaidMenu, enterCanSpend, enterIsSafe, pasteCanSpend } from './terminalPaidMenu'

const root = resolve(__dirname, '../../..')
const cases = JSON.parse(readFileSync(resolve(root, 'backend/tests/data/paid_option_cases.json'), 'utf8')) as {
  paid_options: string[]
  menus: [string, string[], number[]][]
}

const BOX = ['────────', '❯ ', '────────', '  ? for shortcuts']

describe('endsOnPaidMenu', () => {
  it.each([
    ['numbered rows', 'What now?\n❯ 1. Wait\n  2. Buy more credits'],
    ['rows with no number', 'What now?\n❯ Wait\n  Upgrade your plan'],
    ['a row marked "↓", more being out of view', 'What now?\n❯ Wait\n↓ Upgrade your plan'],
    ['a row marked "↑", more being out of view', 'What now?\n↑ Upgrade your plan\n❯ Wait'],
    ['no cursor drawn', 'What now?\n  Wait\n  Upgrade your plan\nEnter to confirm · Esc to cancel'],
    ['its keys folded in a narrow pane', 'What now?\n  Wait\n  Upgrade your\n  plan\nEnter to\nconfirm'],
    ['rows in another language', '接下來？\n› 1. 等待\n  2. 購買點數'],
    ['its keys in another language', '接下來？\n  等待\n  購買點數\nEnter 確認 · Esc 取消'],
    ['status lines below', 'What now?\n❯ 1. Wait\n  2. Turn on extra usage\n\n  Opus · 5h 100%\n  ~/project'],
    ['its keys named above its rows', 'Buy more credits? Press Enter to confirm\n\n\n\n❯ Continue\n  Stop'],
    ['a box around it', '│ What now?\n│ ❯ 1. Wait\n│   2. Buy more credits'],
    ['a long text between its question and its rows', `Buy more credits?\n${'line\n'.repeat(30)}❯ 1. Yes\n  2. No`],
  ])('a menu with %s', (_name, screen) => {
    expect(endsOnPaidMenu(screen)).toBe(true)
  })

  it.each([
    ['an empty screen', ''],
    ['a menu about something else', 'Which size?\n❯ 1. Large\n  2. Small\nEnter to select · Esc to cancel'],
    ['a reply that speaks of credits above an input box', ['You can buy credits on the site:', '  1. Open it', '  2. Pay', '', ...BOX].join('\n')],
    ['a menu far above the input box', ['❯ 1. Wait', '  2. Buy more credits', ...Array(12).fill('line'), ...BOX].join('\n')],
    ['a menu far above a box with no mark', ['❯ 1. Wait', '  2. Buy more credits', ...Array(12).fill('line'), '┃  Ask anything'].join('\n')],
    ['an input box that names its keys', 'Upgrade done.\n> \nEnter to send · ↑↓ history'],
  ])('not %s', (_name, screen) => {
    expect(endsOnPaidMenu(screen)).toBe(false)
  })

  it.each([
    ['speaks of it', '• I updated the billing module and the upgrade page.'],
    ['speaks of it in another language', '• 已把套件升級完成，也更新了付費頁。'],
    ['ends on what to press', '• Press Enter to continue to the payment page.'],
    ['lists the work', '• Next:\n  1. Fix the billing page\n  2. Upgrade vue'],
    ['is an earlier message with numbers', '› 1. Fix the billing page\n  2. Upgrade vue\n\n• Done.'],
  ])('not an input box with no frame when the reply above it %s', (_name, reply) => {
    for (const box of ['› Ask Codex to do anything', '› ', '› [Pasted Content 1234 chars]']) {
      const screen = `${reply}\n\n${box}\n\n  ? for shortcuts · 100% context left`
      expect(endsOnPaidMenu(screen), box).toBe(false)
      expect(endsOnPaidMenu(screen, 'Fix the billing page'), box).toBe(false)
    }
  })

  it('not an input box with its status line right under it', () => {
    expect(endsOnPaidMenu('• I updated the billing module.\n\n› Ask Codex to do anything\n  100% context left')).toBe(false)
  })

  it('a menu with one row that names its keys below is still one', () => {
    expect(endsOnPaidMenu('Buy more credits?\n\n❯ Continue\n\nEnter to confirm · Esc to cancel')).toBe(true)
  })

  it('what was just typed is no menu, but one drawn over it is', () => {
    const typed = 'Write a commit message:\n1. Upgrade vue\n2. Fix the credits page, then press Enter to confirm it works'
    const drawn = '> Write a commit message:\n  1. Upgrade vue\n  2. Fix the credits page, then press\n  Enter to confirm it works'
    expect(endsOnPaidMenu(drawn)).toBe(true)
    expect(endsOnPaidMenu(drawn, typed)).toBe(false)
    expect(endsOnPaidMenu(`${drawn}\n❯ 1. Wait\n  2. Buy more credits`, typed)).toBe(true)
  })
})

describe('a menu that comes up over what was just typed', () => {
  const typed = 'Click Upgrade now. Wait for it.\nThen press Buy more credits or say Yes, and Note the page asks to Turn on extra usage?'
  it.each([
    ['numbered', 'What now?\n❯ 1. Buy more credits\n  2. Wait'],
    ['not numbered', 'What now?\n❯ Buy more credits\n  Wait'],
    ['its keys named', 'What now?\n\n❯ Buy more credits\n  Wait\n\nEnter to confirm · Esc to cancel'],
    ['a limit hit', "You've hit your usage limit.\n❯ Upgrade now\n  Wait"],
    ['a yes or no', 'Turn on extra usage?\n❯ Yes\n  No'],
    ['its marked row on its own', 'What now?\n\n❯ Buy more credits\n\n  Wait'],
  ])('is one whatever the text says: %s', (_name, menu) => {
    expect(endsOnPaidMenu(menu, typed)).toBe(true)
    expect(endsOnPaidMenu(`› ${typed.replace('\n', '\n  ')}\n\n${menu}`, typed)).toBe(true)
  })

  it('is not seen in the text itself, in a box with a frame or without', () => {
    const rows = typed.replace('\n', '\n  ')
    expect(endsOnPaidMenu(`› ${rows}\n\n  ? for shortcuts`, typed)).toBe(false)
    expect(endsOnPaidMenu(`────────\n❯ ${rows}\n────────`, typed)).toBe(false)
  })
})

describe('enterIsSafe and pasteCanSpend', () => {
  const shown = (text: string): string => text.replaceAll('\n', '\n  ')
  const boxes: [string, (text: string) => string][] = [
    ['no frame', (text) => `› ${shown(text)}\n\n  ? for shortcuts · 100% context left`],
    ['two lines', (text) => `────────\n❯ ${shown(text)}\n────────\n  ● high · /effort`],
    ['a frame', (text) => `╭────────╮\n${`> ${shown(text)}`.split('\n').map((line) => `│ ${line} │`).join('\n')}\n╰────────╯\n  ~/project`],
    ['a thick frame', (text) => `┏━━━━━━━━┓\n${`> ${shown(text)}`.split('\n').map((line) => `┃ ${line} ┃`).join('\n')}\n┗━━━━━━━━┛`],
    ['no mark', (text) => `┃  ${text.replaceAll('\n', '\n┃  ')}\n┃\n  ctrl+p commands`],
  ]
  const replies = ['', '● I updated the billing module and the upgrade page.', '• Next:\n  1. Fix the billing page\n  2. Upgrade vue']
  const texts = ['Yes', 'Fix the page', 'Yes, please fix it.\nNow run the tests', 'Continue the work and fix it', 'Upgrade vue to 3.5',
    'Buy more credits page: fix it', 'Fix it\n\nAnd test', '1. Upgrade vue\n2. Fix the credits page', '修正付費頁的升級按鈕']

  it.each(boxes)('Enter follows a text seen in a box with %s, and the next one can be put in', (_name, box) => {
    for (const reply of replies) {
      const empty = `${reply}\n\n${box('')}`
      expect(pasteCanSpend(empty, '', true), reply).toBe(false)
      for (const text of texts) expect(enterIsSafe(`${reply}\n\n${box(text)}`, text, empty), `${reply} | ${text}`).toBe(true)
      expect(enterIsSafe(`${reply}\n\n${box('[Pasted Content 1234 chars]')}`, 'a long text', empty)).toBe(true)
    }
  })

  it.each(['Ask Codex to do anything', 'Try "fix lint errors"', 'Type your message or @path/to/file', '[Pasted Content 1234 chars]'])('a box that holds %j takes a text', (hint) => {
    for (const reply of replies) for (const [, box] of boxes) expect(pasteCanSpend(`${reply}\n\n${box(hint)}`, '', true), reply).toBe(false)
  })

  const long = 'Fix the page and run every test of it.\nThen write down what you changed, file by file'
  it.each([
    ['a line right under the box', `› ${long.replace('\n', '\n  ')}\n  100% context left`, long],
    ['a short one with a line right under it', '› Fix the page\n  100% context left', 'Fix the page'],
    ['a scrolled box', '╭──────╮\n│ run every test of it, then write down what changed │\n╰──────╯', `${'line\n'.repeat(30)}run every test of it, then write down what changed`],
  ])('Enter follows a text that %s shows the end of', (_name, screen, text) => {
    expect(enterIsSafe(screen, text, '› ')).toBe(true)
  })

  it('Enter waits for a text that is not on screen, was there before, or is above another box', () => {
    for (const text of ['Fix the page', long]) {
      const said = `┃  ${text.replaceAll('\n', '\n┃  ')}`
      expect(enterIsSafe('● Done.\n\n› ', text)).toBe(false)
      expect(enterIsSafe(`${said}\n\n┃  Ask anything`, text, `${said}\n\n┃  Ask anything`)).toBe(false)
      expect(enterIsSafe(`${said}\n\n› Ask Codex to do anything`, text)).toBe(false)
      expect(enterIsSafe(`${said}\n\nWhat now?\n  Pay now\n  Wait`, text, said)).toBe(false)
    }
  })

  it('a row that had the words before the text was put in is not the text', () => {
    const far = 'It is billed on its own.\nSee the docs.\nIt can be turned off.\nIt is off now.\n'
    expect(enterIsSafe(`${far}\n❯ Continue`, 'Continue', `${far}\n❯ Continue`)).toBe(false)
    expect(enterIsSafe(`${far}\n❯ Continue`, 'Continue', `${far}\n❯ `)).toBe(true)
  })

  it('a menu row with the words of the text is not the text', () => {
    const far = 'Turn on extra usage?\nIt is billed on its own.\nSee the docs.\nIt can be turned off.\n'
    expect(enterIsSafe(`${far}❯ Continue\n  Stop`, 'Continue')).toBe(false)
    expect(enterIsSafe(`${far}  Stop\n❯ Continue`, 'Continue')).toBe(false)
    expect(enterIsSafe(`${far}\n  Keep it as it is\n❯ 1. Pay now`, 'Keep it as it is')).toBe(false)
    expect(enterIsSafe('❯ 1. Buy more credits\n\n  Keep it as it is, for now and for later too', 'Keep it as it is, for now and for later too')).toBe(false)
  })

  it('a menu that was there before the text holds the Enter all the same', () => {
    const far = 'Turn on extra usage?\nIt is billed on its own.\nSee the docs.\nIt can be turned off.\n'
    expect(enterIsSafe(`${far}❯ Continue\n  Stop`, 'Continue', `${far}  Stop`)).toBe(false)
    expect(enterIsSafe(`${far}  Stop\n❯ Continue`, 'Continue', `${far}  Stop`)).toBe(false)
    const keep = 'Keep it as it is, for now and for later too'
    expect(enterIsSafe(`❯ 1. Buy more credits\n\n  ${keep}`, keep, '❯ 1. Buy more credits')).toBe(false)
    for (const menu of ['What now?\n❯ 1. Buy more credits\n  2. Wait', 'What now?\n● Buy more credits\n○ Wait']) for (const [, box] of boxes) {
      expect(enterIsSafe(`${box(keep)}\n\n${menu}`, keep, `${box('')}\n\n${menu}`), menu).toBe(false)
    }
  })

  it('what is above the box is no news with nothing known of the screen before', () => {
    expect(enterIsSafe(`● You can buy credits on the site.\n\n${boxes[0][1]('Fix the page and run every test of it')}`, 'Fix the page and run every test of it')).toBe(true)
  })

  it('a row that reads like the text is news too', () => {
    for (const [, box] of boxes) for (const text of ['Buy more credits', 'Click Buy more credits,\nthen tell me what it says']) {
      expect(enterIsSafe(`● Done.\n\nWhat now?\n  Buy more credits\n\n${box(text)}`, text, `● Done.\n\n${box('')}`), text).toBe(false)
    }
  })

  it('a menu like one from before is news, and so is a row a menu came to mark', () => {
    const menu = 'Out of credits\n  Buy more\n  Wait'
    for (const [, box] of boxes) {
      const before = `${menu}\n\n${box('')}`
      expect(enterIsSafe(`${menu}\n\n${box('Fix the page')}`, 'Fix the page', before)).toBe(true)
      expect(enterIsSafe(`${menu}\n\n${menu}\n\n${box('Fix the page')}`, 'Fix the page', before)).toBe(false)
      const shown = `What now?\n  Buy more credits\n\n${box('')}`
      expect(enterIsSafe(`What now?\n❯ Buy more credits\n\n${box('Fix the page')}`, 'Fix the page', shown)).toBe(false)
    }
  })

  it('a menu above a summary is news, whatever of it the text says', () => {
    const text = 'Click\nBuy more credits\nand see what it says'
    for (const [, box] of boxes) {
      expect(enterIsSafe(`What now?\n  Buy more credits\n${box('[Pasted text #1 +3 lines]')}`, text, box(''))).toBe(false)
    }
  })

  it('a reply that goes on over the box may speak of paying, a line under it may not', () => {
    const text = 'Fix the page and run every test of it'
    for (const [, box] of boxes.slice(1, 4)) for (const reply of [
      '● 已完成版本升級', '● I upgraded the package and paid down the debt.', '● Done:\n  1. Upgraded the build\n  2. The payment page is new',
      '● Updated billing.ts\n      12 + upgradePlan()', '│ Plan │ Upgrade │\n│ Pro  │ paid    │',
      '● Done.\n  The upgrade of the payment page is finished, all of it,\n  and the rest of the build is as it was before the change',
    ]) {
      expect(enterIsSafe(`${reply}\n\n${box(text)}`, text, box('')), reply).toBe(true)
      expect(enterIsSafe(`${box(text)}\n${reply}`, text, box('')), `under: ${reply}`).toBe(false)
      expect(enterIsSafe(`${reply}\n\n› ${text}\n\n  100% left`, text, '› \n\n  100% left'), `no frame: ${reply}`).toBe(false)
    }
  })

  it('a menu over the box is one in a frame of its own too, and far up', () => {
    const text = 'Fix the page and run every test of it'
    const notices = Array(14).fill('a notice, too long a row for a menu').join('\n')
    for (const [, box] of boxes.slice(1, 4)) for (const menu of [
      '╭──────────╮\n│ Out of credits │\n│   Buy more     │\n│   Wait         │\n╰──────────╯', '┃ Out of credits\n┃   Buy more\n┃   Wait',
      `Turn on extra usage?\n❯ Continue\n  Stop\n${notices}`, `Turn on extra usage?\n  Continue\n  Stop\nenter to select\n${notices}`,
      `This model is billed on its own.\n❯ Continue\n${notices}`, `This model is billed on its own.\nEnter to confirm\n${notices}`,
    ]) expect(enterIsSafe(`${menu}\n\n${box(text)}`, text, box('')), menu).toBe(false)
    // Its row is not taken for the input box when the text is not seen.
    for (const under of ['  ? for shortcuts · 100% context left', notices]) {
      expect(enterCanSpend(`This model is billed on its own.\n\n› Continue\n\n${under}`, text, boxes[0][1](''), 'codex', true), under).toBe(true)
    }
  })

  describe('a reply folded at a pane\'s width, and a menu', () => {
    const text = 'Fix the page and run every test of it'
    const wide = (char: string): number => (/[\u2e80-\ua4cf\uac00-\ud7a3\uff00-\uffef]/.test(char) ? 2 : 1)
    const cells = (row: string): number => [...row].reduce((sum, char) => sum + wide(char), 0)
    const fold = (row: string, width: number): string[] => {
      const [, head, words] = /^(\s*(?:(?:[●•⎿-]|\d+\.)\s+)?)(.*)$/.exec(row)!
      const rows = [head]
      for (const word of words.match(/[\u2e80-\ua4cf\uff00-\uffef][，。、：]*|[^\s\u2e80-\ua4cf\uff00-\uffef]+|\s+/g) ?? []) {
        if (cells(rows.at(-1)! + word) > width && rows.at(-1)!.trim() !== head.trim()) rows.push(' '.repeat(cells(head)))
        if (word.trim() || rows.at(-1)!.trim()) rows.push(rows.pop()! + word)
      }
      return rows.map((line) => line.trimEnd())
    }
    const drawn = (what: string, width: number): string => what.split('\n').flatMap((row) => fold(row, width - 2)).join('\n')
    const replies = [
      '● 已完成版本升級，測試都通過了，接著要請你審查。', '● 版本更新好了，\n  測試都通過了，\n  接著要請你審查。',
      '● 改好了。\n\n  升級套件的部分已經處理，鎖定檔也一起更新，沒有其他相依被動到。\n\n  接著我會把付費頁的測試補上，補完再跑一次相關的檢查，沒有問題就交給你看。',
      '● 付費頁的升級按鈕已經改好，按下去會先問使用者要不要繼續，不會直接送出，另外也把方案說明的文字整理過一次。',
      '● アップグレードが終わりました。テストはすべて通っています。次は支払い画面の文言を直してから、もう一度確認をお願いします。',
      '● Done.\n\n  The upgrade of the payment page is finished and every test of it passes on this machine.\n\n  Next I will look at the billing report, which still prints two totals.',
      '● Changes:\n  1. Upgraded the build tool to the new major version\n  2. 付費頁改版，按鈕移到右邊，窄的畫面會換行，文字不會被切掉',
      '● Bash(pnpm up)\n  ⎿  Upgraded foo\n     Checked the lock file\n     All packages are fine',
      '● 合計的算法改成這樣：\n\n  const total = price * seats\n  const tax = total * rate\n  return total + tax',
      '● 頁面改好了。\n\n  測試都過了。\n\n  請你看一下。', '● Update Todos\n  ⎿  ☒ 升級套件\n     ☐ 付費頁改版\n     ☐ 補測試',
      '● 結果：\n  ✔ 升級完成\n  ✔ 付費頁通過',
      '● 升級前後：\n\n  ┌──────┬──────┐\n  │ 付費 │ 通過 │\n  │ 升級 │ 通過 │\n  └──────┴──────┘',
    ]
    // Short rows under words of paying: a menu can look just like it, so these are left to the user.
    const either = [
      '● 已完成版本升級，\n  測試都通過了，\n  接著要請你審查。', '● 付費頁改好了。\n\n  測試都過了。\n\n  請你看一下。',
      '● 付費頁的算法改成這樣：\n\n  const total = price * seats\n  const tax = total * rate',
    ]
    const menus = [
      'Out of credits\n  Buy more\n  Wait', '  Out of credits\n  Buy more\n  Wait', '  Out of credits\n\n  Buy more\n  Wait', '  Buy more\n  Wait',
      '  點數用完了，要怎麼做？\n  升級方案\n  先等等', '  クレジットがありません\n  購入する\n  待つ', '  Which plan do you want to pay for?\n\n  Max\n  Wait', 'Out of credits\n\n  Pick one\n\n  Max\n  Wait',
      '  This model is billed on its own.\n\n  Pick one\n\n  Max\n  Wait', '  This model is billed on its own.\n  Go on with it and pay as I go\n  Go back to the other one', '  Go on, it is billed to my card\n  Go back to the other one',
      '  Out of credits\n  Buy more\n  Wait for now.', '  $5 of credits\n  Go on, bill it all to my card\n  Another model for now.', '  Pick one\n  Max\n    20 more credits',
      '  Out of credits\n  More usage from the store now\n  A smaller model until then\n  Wait', '  This model is billed on its own.\n\n  Go on with this model anyway\n  Go back to the other model',
      "You've hit your usage limit.\n❯ Upgrade now\n  Wait", '  Turn on extra usage?\n  Yes\n  No', 'This model draws from extra usage.\n  Continue\n  Go back\n\nEnter to confirm · Esc to cancel',
    ]
    const panes: [string, (width: number) => (inside: string) => string, string, boolean][] = [
      ['claude', (width) => (inside) => `${'─'.repeat(width)}\n❯ ${inside}\n${'─'.repeat(width)}\n  ? for shortcuts`, '●', false],
      ['codex', () => (inside) => `› ${inside}\n\n  100% context left`, '•', true],
    ]

    it('a menu is one with empty rows, pictures or its price under it, a reply\'s mark on its title, and in each language', () => {
      const said: Record<string, [string, string, string]> = {
        en: ['This model is billed on its own', 'Continue', 'Stop'], tw: ['這個模型要另外計費', '繼續用', '先停下'], cn: ['点数用完了，需要充值', '继续用', '先停下'],
        ja: ['クレジットがありません', '続ける', 'やめる'], ko: ['크레딧을 모두 사용했습니다', '계속하기', '멈추기'], es: ['No quedan créditos', 'Seguir', 'Parar'],
        fr: ['Vous n’avez plus de crédits', 'Continuer', 'Arrêter'], de: ['Dein Guthaben ist leer', 'Weiter', 'Stopp'], ru: ['Кредиты закончились', 'Продолжить', 'Остановить'],
        vi: ['Đã hết tín dụng', 'Tiếp tục', 'Dừng lại'], pt: ['Sem créditos', 'Continuar', 'Parar'],
      }
      const shapes: [string, (money: string, a: string, b: string) => string][] = [
        ['at the left edge', (money, a, b) => `${money}\n${a}\n${b}`], ['empty rows', (money, a, b) => `  ${money}\n\n  ${a}\n\n  ${b}`],
        ['two of them', (money, a, b) => `  ${money}\n\n\n  ${a}\n\n\n  ${b}`], ['the price under it', (money, a, b) => `  Go on?\n  ${a}\n  ${b}\n\n  ${money}`],
        ['far over it', (money, a, b) => `  ${money}\n\n  Pick one\n\n  ${a}\n  ${b}`], ['in a frame', (money, a, b) => `┃ ${money}\n┃\n┃ ${a}\n┃ ${b}`],
        ...['○', '▸', '⚡', '$', '[c]', '[ ]', '(1)'].map((mark): [string, (money: string, a: string, b: string) => string] => [mark, (money, a, b) => `  ${money}\n  ${mark} ${a}\n  ${mark} ${b}`]),
        ...['●', '•', '⏺', '✦', '⚠'].flatMap((mark) => ['', '.', '。', '?', ':', '：', ',', ')'].flatMap((end) => ['', '.'].flatMap((stop) => ['', '\n'].map((apart): [string, (money: string, a: string, b: string) => string] =>
          [`${mark}${end}${stop}${apart}`, (money, a, b) => `${mark} ${money}${end}\n${apart}  ${a}${stop}\n${apart}  ${b}${stop}`])))),
      ]
      for (const width of [40, 80]) for (const [agentKey, at, mark, settled] of panes) for (const [language, words] of Object.entries(said)) for (const [shape, menu] of shapes) {
        const box = at(width)
        for (const over of ['', `${mark} 看好了\n\n`, `${mark} 看好了\n`]) {
          const screen = over + drawn(menu(...words), width)
          expect(enterCanSpend(`${screen}\n\n${box(text)}`, text, box(''), agentKey, settled), `${language}, ${shape}:\n${screen}`).toBe(true)
        }
      }
    }, 30_000) // Some 23,000 screens: a second alone, over five with the whole suite beside it.

    it('rows its log has as a message are the reply, whole and from its mark on', () => {
      const long = '● 前面說的都做完了，這一段是比較長的說明，把每一個步驟都寫出來，讓看的人知道做了什麼、為什麼這樣做，以及接下來要注意的地方。畫面上的文字也都看過一次，窄的分格會自動換行，不會被切掉，按鈕和旁邊的說明都對齊了，顏色和間距也照原本的樣式。每一種語言的長度也比對過，最長的那一種在最窄的分格裡還是看得完整，沒有哪一句需要另外縮短。\n\n  付費頁改好了。\n\n  測試都過了。'
      const log: [string, string][] = [
        ['● 已完成版本升級。\n  測試都通過了。\n  接著請你審查。', '已完成版本**升級**。\n測試都通過了。\n接著請你審查。'],
        ['● 付費頁的算法改成這樣：\n\n  const total = price * seats\n  const tax = total * rate', '付費頁的算法改成這樣：\n\n```ts\nconst total = price * seats\nconst tax = total * rate\n```'],
        ['● Bash(pnpm test)\n  ⎿  Tests are done\n     Upgraded the snapshots\n     All of it passes', 'Tests are done\nUpgraded the snapshots\nAll of it passes'],
        [long, long.slice(2)],
      ]
      const menu = '  Out of credits\n  Max\n  Wait'
      for (const [agentKey, at, mark, settled] of panes) for (const [reply, message] of log) {
        const box = at(80)
        const holds = (over: string, said: string[]): boolean => enterCanSpend(`${over}\n\n${box(text)}`, text, box(''), agentKey, settled, said)
        const over = drawn(reply.replace('●', mark), 80)
        expect(holds(over, []), reply).toBe(true)
        expect(holds(over, ['Another one.', message]), reply).toBe(false)
        // More of it than is on screen, or other words: not that message.
        for (const other of [`${message}\nAnd more.`, `So: ${message}`, message.slice(1)]) expect(holds(over, [other]), other).toBe(true)
        // A menu under it, close or not, and one that the message quotes.
        for (const gap of ['\n', '\n\n']) expect(holds(over + gap + menu, [message]), reply).toBe(true)
        for (const quote of [`${message}\n\nOut of credits\nMax\nWait`, `Out of credits\nMax\nWait\n\n${message}`]) {
          for (const alone of [menu, menu.replace(' ', mark)]) expect(holds(alone, [quote]), quote).toBe(true)
        }
      }
      // Its mark over the top of the screen: the end of a long one is it still, a few words are not.
      for (const [agentKey, at, , settled] of panes) {
        const holds = (over: string): boolean => enterCanSpend(`${over}\n\n${at(40)(text)}`, text, at(40)(''), agentKey, settled, [long.slice(2)])
        expect(holds(drawn(long, 40).split('\n').slice(1).join('\n')), agentKey).toBe(false)
        expect(holds('  付費頁改好了。\n\n  測試都過了。'), agentKey).toBe(true)
      }
    })

    it('goes by the rows that came up, and a word folded onto a row of its own takes nothing up', () => {
      const box = panes[0][1](40)
      const safe = (screen: string, before: string): boolean => enterIsSafe(`${screen}\n\n${box(text)}`, text, `${before}\n\n${box('')}`)
      const old = 'Out of credits\n  Buy more\n  Wait'
      expect(safe(`${old}\n\n● 已完成版本升級`, old)).toBe(true)
      expect(safe(`Out of credits\n  Wait\n  Buy more`, 'Out of credits\n  Wait')).toBe(false)
      expect(safe(drawn('● 算法改好了，按下去會先問使用者要不要繼續，方案改了以後會重新算：\n\n  const total = price * seats\n  const tax = total * rate', 40), '')).toBe(true)
      // Its title and the first option fill a row, as a folded paragraph does.
      expect(safe('  This model is billed on its own.\n  Go on.\n\n  Stop.', '')).toBe(false)
      expect(safe('  Out of credits.\n\n  Go on with this model as is.\n  Stop.', '')).toBe(false)
      expect(safe('Out of credits\n  Go on, bill it all to my card\n  Another model for now.', '')).toBe(false)
      // The first option fills a row of a narrow pane by itself, under a title that folds or not.
      for (let width = 34; width <= 48; width++) for (const title of ['This model is billed on its own from today.', 'Out of credits.']) {
        const narrow = panes[0][1](width)
        for (const options of ['Go on with this model for now\n  Stop.', 'Go on with this model for now\n  A smaller model.', 'Go on with this model for now\n  API key.', 'Go on with this model (now)\n  Stop.', 'Go on with this model for now,\n  Stop.']) for (const over of ['', '● Done.\n\n']) {
          const menu = drawn(`  ${title}\n\n  ${options}`, width)
          expect(enterIsSafe(`${over}${menu}\n\n${narrow(text)}`, text, narrow('')), `${width}: ${over}${menu}`).toBe(false)
        }
      }
      // A reply folded there goes on in small letters, or after the end of a sentence.
      for (const rest of ['the upgrade of the page is all\n  done.', 'all of it is upgraded by now.\n  Next.', 'it is upgraded (the page too.)\n  Next.', 'the page is upgraded by now so\n  I am done.']) {
        const narrow = panes[0][1](38)
        expect(enterIsSafe(`● Done.\n\n  ${rest}\n\n${narrow(text)}`, text, narrow('')), rest).toBe(true)
      }
      // Rows too long for a menu's, though nothing folded them.
      const long = panes[0][1](120)
      expect(enterIsSafe(`● Done.\n\n  the upgrade of the payment page\n  the rest of the build and its tests\n\n${long(text)}`, text, long(''))).toBe(true)
      expect(safe('● The page and all the tests of it are\n  done now and the old plan was\n  upgraded.', '')).toBe(true)
    })

    it.each([40, 50, 64, 80, 120].flatMap((width) => panes.map((pane) => [width, ...pane] as const)))('%i columns, %s', (width, agentKey, at, mark, settled) => {
      const box = at(width)
      const holds = (over: string): boolean => enterCanSpend(`${over}\n\n${box(text)}`, text, box(''), agentKey, settled)
      const marked = replies.map((reply) => drawn(reply.replace('●', mark), width))
      for (const reply of marked) {
        expect(holds(reply), reply).toBe(false)
        // Its first rows are over the top of the screen.
        expect(holds(reply.split('\n').slice(1).join('\n')), `cut: ${reply}`).toBe(false)
      }
      for (const reply of either.map((rows) => rows.replace('●', mark))) expect(holds(reply), reply).toBe(true)
      for (const menu of menus.map((rows) => drawn(rows, width))) for (const over of ['', ...marked.flatMap((reply) => [`${reply}\n`, `${reply}\n\n`])]) {
        expect(holds(over + menu), over + menu).toBe(true)
      }
    })
  })

  it('with its CLI quiet, a short text with no frame and words under the box still hold it', () => {
    const none = boxes[0][1]
    const long = 'Fix the page and run every test of it'
    expect(enterIsSafe('This model is billed on its own.\n\n› Continue\n\n  Stop', 'Continue', none(''), true)).toBe(false)
    expect(enterIsSafe(`● 已完成版本升級\n${none('Yes')}`, 'Yes', none(''), true)).toBe(false)
    for (const text of [long, 'Fix the page\nand test it']) expect(enterIsSafe(`● 已完成版本升級\n${none(text)}`, text, none(''), true), text).toBe(true)
    for (const [, box] of boxes.slice(1, 4)) {
      expect(enterCanSpend(`● 已完成版本升級\n${box('▤ 12 lines')}`, long, box(''), 'codex', true)).toBe(false)
      expect(enterCanSpend(`${box('▤ 12 lines')}\nThis model is billed on its own. Continue?`, long, box(''), 'codex', true)).toBe(true)
    }
  })

  it('tells a short answer in a frame from a row with a rule under it', () => {
    const asked = 'Turn on extra usage?\n\n'
    expect(enterIsSafe(`${asked}${boxes[1][1]('Yes')}`, 'Yes', `${asked}${boxes[1][1]('')}`)).toBe(true)
    expect(enterIsSafe(`${asked}❯ Yes\n────────\n  No`, 'Yes', asked)).toBe(false)
  })

  it('a text in a thick frame is held up to the empty row of the frame', () => {
    expect(boxHolds('┃ ❯ Fix the page\n┃\n┃  Build · Model', 'Fix the page')).toBe(true)
  })

  it('a list in a reply that starts with a dot is no menu, with the input box under it', () => {
    expect(pasteCanSpend('● Two ways:\n  Buy more credits\n  Wait\n\n› ', '', true)).toBe(false)
  })

  it('a hint in a box is no answer to a reply that asks nothing', () => {
    expect(pasteCanSpend('● You can turn on extra usage in settings.\n\n› Type a message', '', true)).toBe(false)
  })

  it.each([
    ['its status line right under it', '› [Pasted Content 1234 chars]\n  100% context left'],
    ['an arrow for a mark', '→ [Pasted text #1 +12 lines]\n\n  ~/project'],
    ['an arrow and its status line right under it', '→ [Pasted text #1 +12 lines]\n  ~/project'],
    ['no mark', '│ [Pasted text #1 +12 lines] │'],
    ['its lines counted', '> [Pasted ~12 lines]\n\n  ~/project'],
  ])('Enter follows a summary with %s', (_name, screen) => {
    const reply = '● I updated the billing page.\n\n'
    expect(enterIsSafe(reply + screen, 'a long text', reply)).toBe(true)
    expect(enterIsSafe(reply + screen, 'a long text', reply + screen)).toBe(false)
    if (!screen.startsWith('│')) expect(boxHolds(reply + screen, 'a long text')).toBe(true)
  })

  it('a menu that comes up under a summary holds the Enter', () => {
    for (const mark of ['›', '→']) {
      expect(enterIsSafe(`${mark} [Pasted Content 1234 chars]\nBuy more credits?\n❯ 1. Yes\n  2. No`, 'a long text')).toBe(false)
    }
  })

  it('a menu above a summary with no mark, or at an arrow, holds the Enter', () => {
    for (const row of ['│ [Pasted text #1 +12 lines] │', '→ [Pasted text #1 +12 lines]']) {
      expect(enterIsSafe(`Buy more credits?\n❯ 1. Yes\n  2. No\n\n${row}`, 'a long text'), row).toBe(false)
    }
  })

  it('a summary cut at the edge of a narrow pane is one', () => {
    expect(boxHolds('❯ [Pasted text #1 +2\n──────', 'a long text')).toBe(true)
    expect(boxHolds('❯ [Pasted text is odd\n──────', 'a long text')).toBe(false)
  })

  it('a menu with nothing to pay takes a text', () => {
    expect(pasteCanSpend('Pick a model\n❯ Neon\n  Argon', '', true)).toBe(false)
  })

  it('a CLI that takes each character as a key gets none on a screen that can be a menu', () => {
    const menu = 'What now?\n\n› No\n\n  Buy more credits'
    expect(pasteCanSpend(menu, '', false)).toBe(true)
    expect(pasteCanSpend(menu, '', true)).toBe(false)
    expect(pasteCanSpend('What now?\n\n  Buy more credits\n\n› No', '', false)).toBe(true)
    expect(pasteCanSpend('What now?\n\n  Buy more credits\n  Wait', '', false)).toBe(true)
    expect(pasteCanSpend('● Done.\n\n› No', '', false)).toBe(false)
    for (const reply of replies) for (const [, box] of boxes) expect(pasteCanSpend(`${reply}\n\n${box('')}`, '', false), reply).toBe(false)
  })

  it.each(boxes)('no Enter once words of paying come up over a box with %s, or under it', (_name, box) => {
    const text = 'Click Buy more credits,\nthen write down what the page says about it'
    for (const reply of replies) {
      const empty = `${reply}\n\n${box('')}`
      for (const asks of ['Buy more credits?\n❯ 1. Yes\n  2. No', 'Turn on extra usage?\nIt is billed on its own.\nSee the docs.\nIt can be turned off.\n❯ Continue\n  Stop', 'Out of credits. Press Enter to buy more']) {
        for (const typed of ['Continue', 'Fix the page', text]) {
          expect(enterIsSafe(`${reply}\n\n${asks}\n\n${box(typed)}`, typed, empty), `over: ${asks} | ${typed}`).toBe(false)
          expect(enterIsSafe(`${reply}\n\n${box(typed)}\n\n${asks}`, typed, empty), `under: ${asks} | ${typed}`).toBe(false)
        }
      }
      // What was there before, with other numbers too, and the text itself are not news.
      expect(enterIsSafe(`Credits left: 41\n${reply}\n\n${box(text)}`, text, `Credits left: 42\n${empty}`)).toBe(true)
    }
  })

  describe('boxMayHold: another text would go in behind the one that was left', () => {
    const tag = '▤ 12 lines'
    const long = `${'line\n'.repeat(30)}run every test of it, then write down what changed`
    const over = (box: (text: string) => string, text: string): string => `● Done.\n\n${box(text)}`

    it.each(boxes)('in a box with %s', (_name, box) => {
      const [text, before] = ['Fix the page and run every test of it', over(box, '')]
      const left = { text, before, after: over(box, text), emptied: '' }
      expect(boxMayHold(over(box, text), left)).toBe(true)
      expect(boxMayHold(before, left)).toBe(false)
      expect(boxMayHold(`● Done, all of it.\n\n${box('')}`, left)).toBe(false)
      // The user sent it: it is in the reply's place now.
      const sent = `┃  ${text}\n\n● Working`
      expect(boxMayHold(`${sent}\n\n${box('')}`, { ...left, emptied: over(box, text) })).toBe(false)
    })

    it.each(boxes.slice(0, 4))('drawn in words of its own, or scrolled, in a box with %s', (_name, box) => {
      const before = over(box, 'Type a message')
      for (const drawn of [tag, 'run every test of it, then write down what changed']) {
        const left = { text: long, before, after: over(box, drawn), emptied: '' }
        expect(boxMayHold(over(box, drawn), left), drawn).toBe(true)
        expect(boxMayHold(before, left), drawn).toBe(false)
        expect(boxMayHold(over(box, ''), left), drawn).toBe(false)
        // Whatever hint is there once the user pressed Enter on it.
        expect(boxMayHold(over(box, 'Try another'), { ...left, emptied: over(box, drawn) }), drawn).toBe(false)
        expect(boxMayHold(over(box, 'Try another'), left), drawn).toBe(true)
        expect(boxMayHold(over(box, drawn), { ...left, emptied: over(box, drawn) }), drawn).toBe(true)
        expect(boxMayHold(over(box, drawn), { ...left, emptied: over(box, 'Try another') }), drawn).toBe(true)
        expect(boxMayHold(over(box, drawn), { ...left, after: 'Open it?\n❯ 1. Yes\n  2. No', emptied: over(box, drawn) }), drawn).toBe(true)
      }
    })

    it('in a box with no mark, in words of its own', () => {
      const box = boxes[4][1]
      const left = { text: long, before: over(box, ''), after: over(box, tag), emptied: '' }
      expect(boxMayHold(over(box, tag), left)).toBe(true)
      expect(boxMayHold(over(box, ''), left)).toBe(true)
      expect(boxMayHold(`● Working\n\n${box('')}`, left)).toBe(true)
      expect(boxMayHold(`● Working\n\n${box('')}`, { ...left, emptied: over(box, tag) })).toBe(false)
    })
  })

  it('an Enter on a menu leaves the box as it was', () => {
    expect(boxTakesEnter('● Done.\n\n› ▤ 12 lines\n\n  ? for shortcuts', 'a long text')).toBe(true)
    expect(boxTakesEnter('› 1. Fix it\n  2. Test it\n\n  ? for shortcuts', '1. Fix it\n2. Test it')).toBe(true)
    expect(boxTakesEnter('Open it?\n❯ 1. Yes\n  2. No', 'a long text')).toBe(false)
    expect(boxTakesEnter('Buy more credits?\n❯ Yes\n  No', 'a long text')).toBe(false)
    expect(boxTakesEnter('Trust this folder?\n❯ Yes\n  No', 'a long text')).toBe(false)
    expect(boxTakesEnter('Buy more credits?\n\n❯ Yes\n\n  No', 'a long text')).toBe(false)
    expect(boxTakesEnter('Open it?\n\n❯ 1. Yes\n\n  2. No', 'a long text')).toBe(false)
    expect(boxTakesEnter('────────\n❯ 1. Fix it, 12 lines\n────────', 'a long text')).toBe(true)
    expect(boxTakesEnter('Trust this folder?\n  Yes\n❯ No', 'a long text')).toBe(false)
    for (const [, box] of boxes) expect(boxTakesEnter(`● Done.\n\n${box('▤ 12 lines')}`, 'a long text')).toBe(true)
  })

  const menus: [string, string][] = [
    ['a yes or no', 'Turn on extra usage?\n❯ Yes\n  No'],
    ['one that goes on', 'Out of quota. Turn on extra usage?\n❯ Continue\n  Stop'],
    ['a limit hit', "You've hit your usage limit.\n❯ Upgrade\n  Wait"],
    ['one that names it', 'What now?\n❯ Buy more credits\n  Wait'],
    ['a dot for a cursor', 'Turn on extra usage?\n● Yes\n○ No'],
    ['a dot and no other', "You've hit your usage limit.\n\n  ● Upgrade now\n    Wait"],
    ['rows apart, on a yes', 'Turn on extra usage?\n\n❯ Yes\n\n  No'],
    ['rows apart, on an upgrade', "You've hit your usage limit.\n\n❯ Upgrade now\n\n  Wait"],
    ['notices under it', `Turn on extra usage?\n> Yes\n  No\n${Array(14).fill('a notice').join('\n')}`],
    ['notices under its numbers', `What now?\n> 1. Buy more credits\n  2. Wait\n${Array(14).fill('a notice').join('\n')}`],
    ['a dot and rows apart, on an upgrade', "You've hit your usage limit.\n\n● Upgrade now\n\n○ Wait"],
    ['a dot and rows apart, on a yes', 'Turn on extra usage?\n\n● Yes\n\n○ No'],
    ['a dot on another row', 'What now?\n● Wait\n○ Buy more credits'],
    ['a thick frame', '┏━━━━┓\n┃ Turn on extra usage? ┃\n┃ ❯ Yes ┃\n┃   No ┃\n┗━━━━┛'],
  ]
  it.each(menus)('neither the text nor Enter goes into a menu with %s', (_name, menu) => {
    expect(pasteCanSpend(menu, '', true)).toBe(true)
    for (const text of [...texts, 'Upgrade now', 'Buy more credits', 'Continue', 'Upgrade']) {
      expect(enterIsSafe(menu, text), text).toBe(false)
      expect(enterIsSafe(`${boxes[0][1](text)}\n\n${menu}`, text), `under a box: ${text}`).toBe(false)
    }
  })

  it.each(cases.paid_options)('no Enter on %j, whatever of it the text says', (option) => {
    for (const text of [option, `Do it.\n${option}`, `${option} page: fix it`, `${option}\nand test it`, `${option}, please`]) {
      for (const menu of [`❯ ${option}\n  Wait`, `┃ ❯ ${option}\n┃\n┃   Wait`, `● ${option}\n○ Wait`, `❯ ${option}\n\n  Wait`, `  ${option}\n  Wait`]) {
        expect(enterIsSafe(`What now?\n${menu}`, text), menu).toBe(false)
      }
    }
  })
})

describe('enterCanSpend', () => {
  const TEXT = 'please look\nat the failing test'
  const box = (inside = ''): string => `────────\n❯ ${inside}\n────────`
  const MENU = 'Turn on extra usage?\n\n❯ Yes\n\n  No'
  const own = box('▤ 12 lines')
  const can = (screen: string, agentKey: string, before = box(), text = TEXT): boolean => enterCanSpend(screen, text, before, agentKey)

  it('a CLI known to show what it took is waited for', () => {
    for (const screen of [own, '● Reading the files', '']) expect(can(screen, 'claude'), screen).toBe(true)
    expect(can(box('[Pasted text #1 +1 lines]'), 'claude')).toBe(false)
  })

  it.each(['grok', 'a-cli-of-their-own', ''])('any other, "%s", is not, but for a menu that can charge', (agentKey) => {
    for (const screen of [own, '● Reading the files', '']) expect(can(screen, agentKey), screen).toBe(false)
    for (const screen of [MENU, `${own}\n\n${MENU}`, `${MENU}\n\n${own}`]) expect(can(screen, agentKey), screen).toBe(true)
  })

  it('nor when words of paying came up since', () => {
    const news = 'Your plan is used up. Extra usage is billed.'
    expect(can(`${news}\n${own}`, 'grok')).toBe(true)
    expect(can(`${news}\n${own}`, 'grok', `${news}\n${box()}`)).toBe(false)
    expect(can('You have 40 credits left.\n' + own, 'grok', 'You have 41 credits left.\n' + box())).toBe(false)
    // Not known what was there before, or the text's own words.
    expect(can(`${news}\n${own}`, 'grok', '')).toBe(false)
    const text = 'fix the credits page\nand its test'
    expect(can(box('▤ fix the credits page… 2 lines'), 'grok', box(), text)).toBe(false)
    expect(can(`${own}\n\n${MENU}`, 'grok', box(), text)).toBe(true)
    // Seen in the box, a menu over it counts whatever the text speaks of.
    expect(can(`Buy more?\n❯ 1. Yes\n  2. No\n\n${box(text)}`, 'grok', box(), text)).toBe(true)
  })
})

describe('the wordings shared with the main window', () => {
  it('are the same file', () => {
    const read = (path: string): string => readFileSync(resolve(root, path), 'utf8').replaceAll('\r\n', '\n')
    expect(read('packages/plugin-ui/src/paidOption.ts')).toBe(read('src/renderer/src/lib/paidOption.ts'))
  })

  it.each(cases.paid_options)('stop on a menu that offers %j', (option) => {
    expect(endsOnPaidMenu(`What now?\n❯ 1. Wait\n  2. ${option}`), 'numbered').toBe(true)
    expect(endsOnPaidMenu(`What now?\n\n❯ Wait\n  ${option}\n\nEnter to confirm`), 'its keys named').toBe(true)
    expect(endsOnPaidMenu(`What now?\n❯ Wait\n  ${option}`), 'neither').toBe(true)
    expect(endsOnPaidMenu(`What now?\n\n❯ ${option}\n\n  Wait`), 'the marked row, on its own').toBe(true)
  })

  it.each(cases.menus.filter(([, , paid]) => paid.length))('stop on %j with %j', (question, options) => {
    expect(endsOnPaidMenu(`${question}\n${options.map((o, i) => `${i ? ' ' : '❯'} ${i + 1}. ${o}`).join('\n')}`), 'numbered').toBe(true)
    expect(endsOnPaidMenu(`${question}\n${options.map((o, i) => `${i ? ' ' : '❯'} ${o}`).join('\n')}`), 'not numbered').toBe(true)
  })
})

describe('boxHolds', () => {
  const text = 'Fix the page\nand test it'
  it.each([
    ['its first row', '› Fix the page\n  and test it', true],
    ['a summary of it', '› [Pasted Content 1234 chars]', true],
    ["another CLI's summary", '────\n❯ [Pasted text #1 +20 lines]\n────', true],
    ['nothing', '────\n❯ \n────', false],
    ['a hint', '› Ask Codex to do anything', false],
    ['nothing, with the text sent above', '› Fix the page\n  and test it\n\n› Ask Codex to do anything', false],
    ['no box at all', 'Fix the page', false],
    ['a row that ends inside a word', '› Fix the pa\n  ge and test it\n\n  ? for shortcuts', true],
    ['its first letter only', '› F', false],
    ['its first row and a status line', '› Fix the page\n  ? for shortcuts', false],
    ['its first row only', '› Fix the page\n\n  ? for shortcuts', false],
    ['more than it', '› Fix the page\n  and test it now', false],
    ['another row right after it', '› Fix the page\n  and test it\n  then stop', false],
    ['the text at an arrow', '→ Fix the page\n  and test it', true],
    ['a summary and more', '› [Pasted Content 1234 chars] now', false],
  ])('%s', (_name, screen, held) => expect(boxHolds(screen, text)).toBe(held))

  it.each([
    ['whole', '› Fix it\n\n  And test\n\n  ? for shortcuts', true],
    ['whole, in a box with a frame', '────\n❯ Fix it\n\n  And test\n────\n  ? for shortcuts', true],
    ['up to the empty line', '› Fix it\n\n  ? for shortcuts', false],
    ['with more after it', '› Fix it\n\n  And test it all\n\n  ? for shortcuts', false],
  ])('a text with an empty line in it, %s', (_name, screen, held) => expect(boxHolds(screen, 'Fix it\n\nAnd test')).toBe(held))
})
