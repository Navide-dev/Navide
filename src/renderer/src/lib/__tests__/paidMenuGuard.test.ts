// What is left for the user on a screen that could be a menu with a paid row.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { AGENT_SPECS } from '../../platform/plugin-shell/agents'
import { createPaidMenuGuard, paidMenuHoldsKeys, pasteThenEnter } from '../paidMenuGuard'
import { screenShowsPaidMenu } from '../paneAnswerKeys'
import { enterCanSpend, pasteCanSpend } from '../terminalPaidMenu'

const rule = '─'.repeat(40)
const box = (inside = ''): string => `${rule}\n❯ ${inside}\n${rule}`
const MENU = 'Turn on extra usage?\n\n❯ Yes\n\n  No'
const TEXT = 'please look at the failing test'

function guard(...first: string[]) {
  const state = { screens: first }
  const onLeft = vi.fn()
  return { state, onLeft, guard: createPaidMenuGuard({ agentKey: () => 'claude', screens: () => state.screens, onLeft }) }
}

it('reads the screen with the same file the plugin panel uses', () => {
  const read = (path: string): string => readFileSync(resolve(process.cwd(), path), 'utf8')
  expect(read('src/renderer/src/lib/terminalPaidMenu.ts')).toBe(read('packages/plugin-ui/src/terminalPaidMenu.ts'))
})

describe('enterCanSpend', () => {
  it('goes by the text in the box, and with nothing to read there is none', () => {
    expect(enterCanSpend(box(TEXT), TEXT, '', 'claude')).toBe(false)
    for (const screen of [MENU, '● Reading the files\n', '']) expect(enterCanSpend(screen, TEXT, '', 'claude'), screen).toBe(true)
  })

  it.each([...AGENT_SPECS.map((spec) => spec.agentKey).filter((key) => !['claude', 'terminal'].includes(key)), 'a-cli-of-their-own'])('goes by the menu alone for %s, whose screens with a text pasted in we do not have', (agentKey) => {
    for (const screen of [box('▤ 12 lines'), box(TEXT), '● Reading the files\n', '']) expect(enterCanSpend(screen, TEXT, box(), agentKey), screen).toBe(false)
    for (const [name, menu] of KNOWN) {
      expect(enterCanSpend(menu, TEXT, box(), agentKey), name).toBe(true)
      for (const screen of [`${box('▤ 12 lines')}\n\n${menu}`, `${menu}\n\n${box('▤ 12 lines')}`]) expect(enterCanSpend(screen, TEXT, box(), agentKey), `with the box: ${name}`).toBe(true)
    }
    // Not when they were there before, with other numbers too, or are the text's own.
    const said = '● You have 41 credits left.\n'
    expect(enterCanSpend(`${said.replace('41', '40')}${box('▤ 12 lines')}`, TEXT, said + box(), agentKey)).toBe(false)
    expect(enterCanSpend(box('▤ fix the credits page… 12 lines'), `fix the credits page\n${TEXT}`, box(), agentKey)).toBe(false)
  })
})

// Every menu with a paid row there is a sample of, as each CLI draws it, and
// the shared wordings.
const cases = JSON.parse(readFileSync(resolve(process.cwd(), 'backend/tests/data/paid_option_cases.json'), 'utf8')) as {
  paid_options: string[]
  menus: [string, string[], number[]][]
}
const KNOWN: [string, string][] = [
  ["Claude Code's limit menu", "You've hit your session limit\nWhat do you want to do?\n❯ 1. Stop and wait for limit to reset\n  2. Switch to usage credits\n\nEnter to confirm · Esc to cancel"],
  ["Claude Code's question on a model that costs extra", 'Switch model?\nYour next response uses extra usage.\n❯ 1. Yes, switch to Opus 5.5\n  2. No, go back\n\nEnter to confirm · Esc to cancel'],
  ["Claude Code's list of models", 'Select model\n❯ 1. Default (recommended)  For daily work\n  2. Opus 5.5 ✔  Draws from extra usage\n\nEnter to set as default · Esc to cancel'],
  ["Antigravity's quota menu", `${rule}\n>\n${rule}\nQuota limit reached  (Google AI Pro)\n\n> Upgrade to AI Ultra\n  You can upgrade to a Google AI Ultra plan to receive higher rate limits.\n  Add AI credits\n  Not now\n\nKeyboard: ↑/↓ Navigate  enter Select  esc Close`],
  ["Codex's numbered menu", '  What do you want to do?\n\n› 1. Buy more credits\n  2. Wait\n\n  Press enter to confirm or esc to cancel'],
  ...cases.menus.filter(([, , paid]) => paid.length).map(([question, rows]): [string, string] => [question, `${question}\n${rows.map((row, at) => `${at ? ' ' : '❯'} ${row}`).join('\n')}`]),
  ...cases.paid_options.map((option): [string, string] => [option, `What now?\n❯ ${option}\n  Wait`]),
]

it.each(KNOWN)('no Enter goes into %s, in place of the text, above the box or under it', (_name, menu) => {
  const took = box('▤ 12 lines')
  for (const screen of [menu, `${menu}\n\n${took}`, `${took}\n\n${menu}`]) {
    expect(enterCanSpend('\n'.repeat(25) + screen, TEXT, box(), 'claude'), screen).toBe(true)
    expect(enterCanSpend(screen, TEXT, box(), 'claude'), screen).toBe(true)
  }
})

describe("Antigravity's quota menu with status lines under it", () => {
  const status = 'auto · Gemini Neon · high'
  const menu = (cursor: number): string => [rule, '>', rule, 'Quota limit reached  (Google AI Pro)',
    ...['Upgrade to AI Ultra', 'Add AI credits', 'Switch model', 'Not now'].flatMap((row, at) => [`${at === cursor ? '>' : ' '} ${row}`, '  What it does, in', 'a folded line']),
    'Keyboard: ↑/↓ Navigate', 'enter Select  esc Close'].join('\n')

  it.each([0, 1, 2, 3])('takes no text and no Enter with the cursor on row %i, however many there are', (cursor) => {
    for (const under of [0, 9, 15]) {
      const screen = [menu(cursor), ...Array.from({ length: under }, (_, i) => `plugin ${i}: ready`)].join('\n')
      expect(pasteCanSpend(screen, '', true), screen).toBe(true)
      expect(enterCanSpend(screen, TEXT, '', 'antigravity'), screen).toBe(true)
    }
  })

  const reply = '✦ You can buy more credits or upgrade the plan on the billing page.\n  The extra usage is billed monthly.\n'
  it.each([
    ['an empty box', `${reply}\n${rule}\n>\n${rule}\n${status}`],
    ['a box with a hint', `${reply}\n${rule}\n> Type your message\n${rule}\n${status}`],
    ['a box with no frame', `${reply}\n> Type your message\n\n${status}`],
    ['a box with no frame, on its status line', `${reply}\nline\nline\nline\n> Type your message\n  ${status}`],
    ['the box back under a menu that was closed', `${menu(3)}\n${rule}\n>\n${rule}\n${status}`],
    ['the box back with words in it', `${menu(0)}\n${rule}\n> hello\n${rule}\n${status}`],
  ])('does not hold %s', (_what, screen) => {
    expect(pasteCanSpend(screen, '', true)).toBe(false)
    expect(screenShowsPaidMenu(screen)).toBe(false)
  })
})

describe('what an AI dock asks', () => {
  it('holds its paste, and its Enter until the text is seen', () => {
    expect(paidMenuHoldsKeys(MENU)).toBe(true)
    expect(paidMenuHoldsKeys(box())).toBe(false)
    expect(paidMenuHoldsKeys(MENU, { text: TEXT, before: box(), agentKey: 'claude' })).toBe(true)
    expect(paidMenuHoldsKeys(box(TEXT), { text: TEXT, before: box(), agentKey: 'claude' })).toBe(false)
  })
})

describe('pasteThenEnter', () => {
  const run = async (screen: (since: number) => string | string[], opts: { agentKey?: string; paste?: boolean; enter?: boolean } = {}) => {
    vi.useFakeTimers()
    try {
      const keys: string[] = []
      let at = 0
      const done = pasteThenEnter({
        screens: () => [screen(at ? Date.now() - at : -1)].flat(),
        paste: (text) => { at = Date.now(); keys.push(text); return opts.paste ?? true },
        enter: () => { keys.push('Enter'); return opts.enter ?? true },
      }, TEXT, opts.agentKey ?? 'claude')
      await vi.advanceTimersByTimeAsync(20_000)
      return { how: await done, keys }
    } finally {
      vi.useRealTimers()
    }
  }

  it('submits a text once it is in the box', async () => {
    expect(await run((since) => box(since >= 0 ? TEXT : ''))).toEqual({ how: 'sent', keys: [TEXT, 'Enter'] })
    expect(await run((since) => box(since >= 3_000 ? TEXT : ''))).toEqual({ how: 'sent', keys: [TEXT, 'Enter'] })
    expect(await run(() => box(), { agentKey: 'codex' })).toEqual({ how: 'sent', keys: [TEXT, 'Enter'] })
  })

  it('leaves it to the user when it is not seen, or a menu comes up over it', async () => {
    expect(await run(() => box())).toEqual({ how: 'left', keys: [TEXT] })
    for (const agentKey of ['claude', 'codex']) {
      expect(await run((since) => (since >= 0 ? `${box(TEXT)}\n${MENU}` : box()), { agentKey }), agentKey).toEqual({ how: 'left', keys: [TEXT] })
    }
    expect(await run((since) => box(since >= 0 ? TEXT : ''), { enter: false })).toEqual({ how: 'left', keys: [TEXT, 'Enter'] })
  })

  it('looks above a low window too', async () => {
    expect(await run(() => [box(), MENU], { agentKey: 'codex' })).toEqual({ how: 'not-pasted', keys: [] })
    expect(await run((since) => (since >= 0 ? [box(TEXT), MENU] : [box()]), { agentKey: 'codex' })).toEqual({ how: 'left', keys: [TEXT] })
  })

  it('pastes nothing into a menu, and no Enter follows a paste that did not go', async () => {
    expect(await run(() => MENU)).toEqual({ how: 'not-pasted', keys: [] })
    expect(await run((since) => box(since >= 0 ? TEXT : ''), { paste: false })).toEqual({ how: 'not-pasted', keys: [TEXT] })
  })
})

describe('createPaidMenuGuard', () => {
  it('asks the taller screen of a low pane too', () => {
    const low = guard('  No', MENU)
    expect(low.guard.typingIsTheirs('p1', true)).toBe(true)
    expect(low.guard.enterIsTheirs('p1', TEXT, box())).toBe(true)
    // Its own rows show the text in the box, and those above them the menu.
    expect(guard(box(TEXT), MENU).guard.enterIsTheirs('p1', TEXT, box())).toBe(true)
    expect(guard(box(TEXT), box(TEXT)).guard.enterIsTheirs('p1', TEXT, box())).toBe(false)
  })

  it('tells the user once, and again only after the pane was let go', () => {
    const { guard: g, onLeft } = guard(MENU)
    g.leave('p1', TEXT, box())
    g.leave('p1', TEXT, box())
    expect(onLeft).toHaveBeenCalledOnce()
    g.done('p1')
    g.leave('p1')
    expect(onLeft).toHaveBeenCalledTimes(2)
  })

  it('tells it again when the same text stops once more and the notice was closed', () => {
    let up = true
    const onLeft = vi.fn()
    const g = createPaidMenuGuard({ agentKey: () => 'claude', screens: () => [MENU], onLeft, saying: () => up })
    const again = (): void => { g.gone('p1'); g.leave('p1', TEXT, box()) }
    again()
    again()
    expect(onLeft).toHaveBeenCalledOnce()
    up = false
    again()
    expect(onLeft).toHaveBeenCalledTimes(2)
    // A look at the same stop says nothing.
    g.leave('p1')
    expect(onLeft).toHaveBeenCalledTimes(2)
  })

  it('waits while the screen it was left on stays as it was', () => {
    const { guard: g, state } = guard(MENU)
    expect(g.waits('p1')).toBe(false)
    g.leave('p1', TEXT, box())
    expect(g.waits('p1')).toBe(true)
    state.screens = [box(TEXT)]
    expect(g.waits('p1')).toBe(false)
  })

  it('keeps the text left in the box, with the screen before it, until another is', () => {
    const { guard: g, state } = guard(MENU)
    g.leave('p1', TEXT, 'before')
    g.leave('p1')
    expect(g.leftText('p1')).toMatchObject({ text: TEXT, before: 'before', held: false })
    state.screens = [box(TEXT)]
    expect(g.leftText('p1')).toMatchObject({ held: true })
    g.leave('p1', 'another', 'later')
    expect(g.leftText('p1')).toMatchObject({ text: 'another', before: 'later' })
    expect(g.leftText('p2')).toBeNull()
  })

  it('does not type again over a text left where no box is in sight', () => {
    const list = "You've hit your usage limit.\n  1. Buy more credits\n  2. Wait"
    const { guard: g, state } = guard(list)
    expect(g.typingIsTheirs('p1', true)).toBe(false)
    g.leave('p1', TEXT, list)
    expect(g.typingIsTheirs('p1', true)).toBe(true)
    state.screens = [`${list}\n${box()}`]
    expect(g.typingIsTheirs('p1', true)).toBe(false)
    state.screens = ['● Done.']
    expect(g.typingIsTheirs('p1', true)).toBe(true)
  })

  it('does not type again while the box holds what it made of the text, until a turn began and it is gone', () => {
    let turn = 0
    const state = { screens: [box('▤ 12 lines')] }
    const g = createPaidMenuGuard({ agentKey: () => 'claude', screens: () => state.screens, onLeft: () => {}, turnSince: (_pane, at) => turn > at })
    g.leave('p1', TEXT, box('Try it'))
    expect(g.typingIsTheirs('p1', true)).toBe(true)
    turn = Infinity
    expect(g.typingIsTheirs('p1', true)).toBe(true)
    state.screens = [box('Try another')]
    expect(g.typingIsTheirs('p1', true)).toBe(false)
    turn = 0
    expect(g.typingIsTheirs('p1', true)).toBe(true)
    for (const inside of ['', 'Try it']) {
      state.screens = [box(inside)]
      expect(g.typingIsTheirs('p1', true), inside).toBe(false)
    }
  })

  describe('a text held while a reply came in, once its CLI is quiet', () => {
    const FRAMES: [string, (inside: string) => string][] = [
      ['a frame', (inside) => `╭${rule}╮\n│ > ${inside.padEnd(38)}│\n╰${rule}╯\n  ~/project`],
      ['two lines', (inside) => `${box(inside)}\n  ? for shortcuts`],
      ['no frame', (inside) => `older\n\n› ${inside}\n\n  100% left`],
    ]
    const REPLY = '● 已完成版本升級\n'
    const MENUS = [MENU, 'Quota limit reached\n\n> Upgrade to AI Ultra\n  Add AI credits\n  Not now\n\nKeyboard: ↑/↓ Navigate  enter Select  esc Close',
      "You've hit your usage limit.\n❯ Upgrade now\n  Wait", 'Turn on extra usage?\n● Yes\n○ No', 'Out of credits\n  Buy more\n  Wait', 'Out of credits. Press Enter to buy more']
    const held = (screen: string, before: string, agentKey: string) => {
      const state = { screens: [screen], quiet: false, turn: 0 }
      const g = createPaidMenuGuard({ agentKey: () => agentKey, screens: () => state.screens, onLeft: () => {}, turnSince: (_pane, at) => state.turn > at, quiet: () => state.quiet })
      g.leave('p1', TEXT, before)
      return { state, g }
    }
    const kinds = FRAMES.flatMap(([name, draw]) => [['claude', TEXT], ['codex', TEXT], ['codex', '▤ 12 lines']]
      .filter(([, inside]) => inside === TEXT || name !== 'no frame').map(([agentKey, inside]) => ({ name, draw, agentKey, inside })))

    // Claude always draws its box: with none in sight it gets no Enter.
    it.each(kinds.filter(({ name, agentKey }) => agentKey !== 'claude' || name !== 'no frame'))('gets its Enter, tried once a screen: $agentKey, $name, $inside', ({ draw, agentKey, inside }) => {
      const { state, g } = held(REPLY + draw(inside), draw(''), agentKey)
      expect(g.waits('p1')).toBe(true)
      state.quiet = true
      expect(g.waits('p1')).toBe(false)
      expect(g.typingIsTheirs('p1', true, TEXT)).toBe(false)
      expect(g.settled('p1', TEXT)).toBe(true)
      expect(g.enterIsTheirs('p1', TEXT, draw(''))).toBe(false)
      expect(g.waits('p1')).toBe(true)
      // Another text is not what is in the box.
      expect(g.settled('p1', 'another')).toBe(false)
    })

    it('is tried once more on the same screen when the log of the turn comes after its end', () => {
      const [, draw] = FRAMES[1]
      let said: string[] = []
      const g = createPaidMenuGuard({ agentKey: () => 'codex', screens: () => [`● 付費頁改好了。\n\n  測試都過了。\n\n  請你看一下。\n${draw(TEXT)}`], onLeft: () => {}, quiet: () => true, said: () => said })
      g.leave('p1', TEXT, draw(''))
      expect(g.typingIsTheirs('p1', true, TEXT)).toBe(false)
      expect(g.waits('p1')).toBe(true)
      expect(g.enterIsTheirs('p1', TEXT, draw(''))).toBe(true)
      said = ['付費頁改好了。\n\n測試都過了。\n\n請你看一下。']
      expect(g.waits('p1')).toBe(false)
      expect(g.enterIsTheirs('p1', TEXT, draw(''))).toBe(false)
    })

    it('is no reason to wait for Claude, whose box shows it; one with other words in it is', () => {
      const [, draw] = FRAMES[1]
      const reply = '● 付費頁改好了。\n\n  測試都過了。\n\n  請你看一下。\n'
      const { state, g } = held(reply + draw(TEXT), draw(''), 'claude')
      expect(g.enterIsTheirs('p1', TEXT, draw(''))).toBe(false)
      for (const inside of ['', 'of their own', `${TEXT} and more`, TEXT.slice(5)]) {
        state.screens = [reply + draw(inside)]
        expect(g.enterIsTheirs('p1', TEXT, draw('')), inside).toBe(true)
      }
    })

    it('a look while a turn still runs does not use up the try', () => {
      const [, draw] = FRAMES[1]
      const { state, g } = held(REPLY + draw('▤ 12 lines'), draw(''), 'codex')
      expect(g.typingIsTheirs('p1', true, TEXT)).toBe(true)
      state.quiet = true
      expect(g.waits('p1')).toBe(false)
    })

    it.each(kinds)('gets none on a menu, over the box or under it: $agentKey, $name, $inside', ({ draw, agentKey, inside }) => {
      for (const menu of MENUS) for (const screen of [`${menu}\n\n${draw(inside)}`, `${draw(inside)}\n\n${menu}`, menu]) {
        const { state, g } = held(screen, draw(''), agentKey)
        state.quiet = true
        expect(g.waits('p1'), screen).toBe(true)
        expect(g.enterIsTheirs('p1', TEXT, draw('')), screen).toBe(true)
        // The same when it comes up only now.
        const late = held(REPLY + draw(inside), draw(''), agentKey)
        ;[late.state.quiet, late.state.screens] = [true, [REPLY + screen]]
        expect(late.g.enterIsTheirs('p1', TEXT, draw('')), `late: ${screen}`).toBe(true)
      }
    })

    it.each(kinds)('is not submitted once the user changed it, or when it cannot be read: $agentKey, $name, $inside', ({ draw, agentKey, inside }) => {
      for (const now of [draw(''), draw(`${inside} and more`), draw('of their own'), '', '● Done.']) {
        const { state, g } = held(REPLY + draw(inside), draw(''), agentKey)
        ;[state.quiet, state.screens] = [true, [now && REPLY + now]]
        expect(g.settled('p1', TEXT), now).toBe(false)
        // Nor after a look at it: what is there now is not what was left.
        g.leave('p1')
        expect(g.settled('p1', TEXT), now).toBe(false)
        expect(g.waits('p1'), now).toBe(true)
      }
    })

    it('a summary stays when a turn began since: the user may have sent the text', () => {
      const [, draw] = FRAMES[0]
      const { state, g } = held(REPLY + draw('▤ 12 lines'), draw(''), 'codex')
      ;[state.quiet, state.turn] = [true, Infinity]
      expect(g.waits('p1')).toBe(true)
    })

    it('what was in the box before the text is not the text, nor is an empty box', () => {
      const [, draw] = FRAMES[0]
      for (const inside of ['Try these 3 files', '']) {
        const { state, g } = held(REPLY + draw(inside), draw('Try these 3 files'), 'codex')
        state.quiet = true
        expect(g.settled('p1', TEXT), inside).toBe(false)
      }
    })

    it.each([
      ['the one row of a menu', 'Continue', FRAMES[2][1]], ['one with a number in it', 'Continue with 2 seats', FRAMES[2][1]],
      ['a button in a frame', 'Continue', FRAMES[0][1]], ['a summary with no frame', '▤ 12 lines', FRAMES[2][1]],
    ])('what cannot be told from a menu stays: %s', (_name, inside, draw) => {
      const { state, g } = held(`This model is billed on its own.\n\n${draw(inside)}`, draw(''), 'codex')
      state.quiet = true
      expect(g.settled('p1', TEXT)).toBe(false)
      expect(g.waits('p1')).toBe(true)
      expect(g.enterIsTheirs('p1', TEXT, draw(''))).toBe(true)
    })

    it('a summary claude is not known to draw stays', () => {
      const [, draw] = FRAMES[0]
      const { state, g } = held(REPLY + draw('▤ 12 lines'), draw(''), 'claude')
      state.quiet = true
      expect(g.waits('p1')).toBe(true)
    })
  })

  it('looks until the text is seen, and no longer than told', async () => {
    const { guard: g, state } = guard(box())
    let looks = 0
    const opts = { sleep: async () => { if (++looks === 5) state.screens = [box(TEXT)] }, stop: () => false }
    await g.seen('p1', TEXT, box(), 6_000, opts)
    expect(looks).toBe(5)
    state.screens = [MENU]
    looks = 5
    await g.seen('p1', TEXT, box(), 6_000, opts)
    expect(looks).toBe(35)
    await g.seen('p1', TEXT, box(), 6_000, { ...opts, stop: () => true })
    expect(looks).toBe(35)
  })

  it('clears no box on such a menu', () => {
    const { guard: g, state } = guard(MENU.replaceAll('\n\n', '\n'))
    expect(g.clearingIsTheirs('p1', TEXT)).toBe(true)
    state.screens = [box(TEXT)]
    expect(g.clearingIsTheirs('p1', TEXT)).toBe(false)
  })
})
