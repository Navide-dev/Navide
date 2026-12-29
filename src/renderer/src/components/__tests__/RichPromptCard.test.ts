// @vitest-environment happy-dom
// The Formatted view's prompt card: the CLI's waiting prompt as buttons that
// press exactly the keys Terminal would, and the screen's own text when the
// prompt can't be read (the screen card); a menu on the idle screen too.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import RichPromptCard from '../RichPromptCard.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'

const PERMISSION = [
  'Bash command',
  '  rm -rf build',
  'Do you want to proceed?',
  '❯ 1. Yes',
  "  2. Yes, and don't ask again for rm commands in this project",
  '  3. No, and tell Claude what to do differently (esc)',
].join('\n')

const MULTI = [
  'Which checks should run?',
  '❯ 1. [ ] Lint',
  '  2. [✔] Tests',
  '  3. [ ] Type something.',
].join('\n')

const SINGLE_OTHER = ['Pick a name', '❯ 1. Alpha', '  2. Beta', '  3. Type something.'].join('\n')

let wrapper: VueWrapper | undefined

function card(agent: string, screen: string, status = 'awaiting') {
  const typed: string[] = []
  // Keys sent as typing a line: the card never uses that path.
  const typedAsLine: string[] = []
  const state = { screen, draft: '' }
  const listeners: Array<() => void> = []
  const displayStatus = ref(status)
  const awaitingKind = ref<'permission' | 'question' | null>(null)
  const bridge = {
    paneId: 'p1',
    agentKey: ref(agent),
    displayStatus,
    awaitingKind,
    typeKeys: (data: string) => typedAsLine.push(data),
    answerKeys: (data: string) => typed.push(data),
    draftText: () => state.draft,
    readScreenTail: () => state.screen,
    readVisibleScreen: () => state.screen,
    readStyledScreen: () => state.screen.split('\n').map((t) => ({ sig: t, runs: t ? [{ text: t, style: '' }] : [] })),
    onScreenChange: (l: () => void) => { listeners.push(l); return () => listeners.splice(listeners.indexOf(l), 1) },
    cursorKeysApplication: () => false,
    insertText: () => true,
  } as unknown as PaneInputBridge
  // The card as RichOutputView docks it: inside one pane's .rich-view, above
  // that pane's input box.
  wrapper = mount(
    {
      components: { RichPromptCard },
      template:
        '<div class="pane"><div class="rich-view"><RichPromptCard /><textarea data-testid="rich-composer-input"></textarea></div></div>',
    },
    { global: { plugins: [i18n], provide: { [paneInputKey as symbol]: bridge } }, attachTo: document.body }
  )
  const paint = async (next: string): Promise<void> => {
    state.screen = next
    listeners.forEach((l) => l())
    await vi.advanceTimersToNextFrame()
    await flushPromises()
  }
  return { w: wrapper, typed, typedAsLine, state, displayStatus, awaitingKind, paint }
}

async function settle(): Promise<void> {
  await vi.advanceTimersByTimeAsync(400)
  await flushPromises()
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.useRealTimers()
})

describe('RichPromptCard', () => {
  it('shows nothing while the pane is not waiting on a prompt', () => {
    const { w } = card('claude', PERMISSION, 'running')
    expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
  })

  it('appears when the pane starts waiting and goes when it stops', async () => {
    const { w, displayStatus } = card('claude', PERMISSION, 'running')
    displayStatus.value = 'awaiting'
    await nextTick()
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(3)
    displayStatus.value = 'running'
    await nextTick()
    expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
  })

  it('lists the menu with the cursor row marked, under the question', async () => {
    const { w } = card('claude', PERMISSION)
    await nextTick()
    const options = w.findAll('[data-testid="rich-prompt-option"]')
    expect(options.map((o) => o.text())).toEqual([
      '1Yes',
      "2Yes, and don't ask again for rm commands in this project",
      '3No, and tell Claude what to do differently (esc)',
    ])
    expect(options[0].classes()).toContain('current')
    expect(w.find('[data-testid="rich-prompt-heading"]').text()).toContain('Do you want to proceed?')
  })

  it('reads a menu the CLI draws inside a box, without the box or the CLI\'s own input line', async () => {
    const boxed = [
      '> ',
      '╭──────────────────────────╮',
      '│ Bash command             │',
      '│   pnpm test:run          │',
      '│                          │',
      '│ Do you want to proceed?  │',
      '│ ❯ 1. Yes                 │',
      '│   2. No                  │',
      '╰──────────────────────────╯',
    ].join('\n')
    const { w, typed } = card('claude', boxed)
    await nextTick()
    const options = w.findAll('[data-testid="rich-prompt-option"]')
    expect(options.map((o) => o.text())).toEqual(['1Yes', '2No'])
    const heading = w.find('[data-testid="rich-prompt-heading"]').text()
    expect(heading).toContain('Do you want to proceed?')
    expect(heading).not.toMatch(/[│╭>]/)
    expect(w.find('[data-testid="rich-prompt-raw"]').exists()).toBe(false)
    await options[1].trigger('click')
    await settle()
    expect(typed).toEqual(['2'])
  })

  it('presses the option\'s digit, as typing it in Terminal does — a permanent allow included', async () => {
    const { w, typed } = card('claude', PERMISSION)
    await nextTick()
    await w.findAll('[data-testid="rich-prompt-option"]')[1].trigger('click')
    await settle()
    expect(typed).toEqual(['2'])
  })

  it('sends the arrows, Enter, Esc and digits it is given as the terminal encodes them', async () => {
    const { w, typed } = card('codex', PERMISSION)
    await nextTick()
    const root = w.find('[data-testid="rich-prompt-card"]')
    for (const key of ['ArrowDown', 'ArrowUp', 'Enter', 'Escape', '3']) await root.trigger('keydown', { key })
    await root.trigger('keydown', { key: 'Tab', shiftKey: true })
    await root.trigger('keydown', { key: 'c', metaKey: true })
    expect(typed).toEqual(['\x1b[B', '\x1b[A', '\r', '\x1b', '3', '\x1b[Z'])
  })

  it('follows the cursor as the screen changes', async () => {
    const { w, state } = card('claude', PERMISSION)
    await nextTick()
    state.screen = PERMISSION.replace('❯ 1. Yes', '  1. Yes').replace('  2. Yes, and', '❯ 2. Yes, and')
    await settle()
    expect(w.findAll('[data-testid="rich-prompt-option"]')[1].classes()).toContain('current')
  })

  it('takes the keyboard from its own input box when a prompt appears, and gives it back after', async () => {
    const { w, displayStatus } = card('claude', PERMISSION, 'running')
    const composer = w.find('[data-testid="rich-composer-input"]').element as HTMLElement
    composer.focus()
    displayStatus.value = 'awaiting'
    await settle()
    expect(document.activeElement).toBe(w.find('[data-testid="rich-prompt-card"]').element)
    displayStatus.value = 'running'
    await settle()
    expect(document.activeElement).toBe(composer)
  })

  it('takes the keyboard when the view opens on a prompt, even after the input box focused itself', async () => {
    const { w } = card('claude', PERMISSION)
    ;(w.find('[data-testid="rich-composer-input"]').element as HTMLElement).focus()
    await settle()
    expect(document.activeElement).toBe(w.find('[data-testid="rich-prompt-card"]').element)
  })

  it('waits while a dialog covers the pane: Enter answers nothing, and the card has the keyboard once it closes', async () => {
    const { w, typed, displayStatus } = card('claude', PERMISSION, 'running')
    ;(document.activeElement as HTMLElement | null)?.blur()
    const dialog = document.createElement('div')
    dialog.className = 'nv-modal-overlay'
    document.body.appendChild(dialog)
    displayStatus.value = 'awaiting'
    await settle()
    expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(true)
    ;(document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    expect(typed).toEqual([])
    expect(document.activeElement).toBe(document.body)
    dialog.remove()
    await settle()
    expect(document.activeElement).toBe(w.find('[data-testid="rich-prompt-card"]').element)
  })

  it('never takes the keyboard from another pane or another part of the window', async () => {
    const other = document.createElement('textarea')
    other.className = 'xterm-helper-textarea'
    document.body.appendChild(other)
    other.focus()
    const { w, displayStatus } = card('claude', PERMISSION, 'running')
    displayStatus.value = 'awaiting'
    await settle()
    expect(document.activeElement).toBe(other)
    expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(true)
    other.remove()
  })

  it('ticks boxes with their digit and submits a multi-select from its last box', async () => {
    const { w, typed } = card('claude', MULTI)
    await nextTick()
    expect(w.findAll('.rpc-box').map((b) => b.text())).toEqual(['☐', '☑', '☐'])
    await w.findAll('[data-testid="rich-prompt-option"]')[0].trigger('click')
    await settle()
    await w.find('[data-testid="rich-prompt-submit"]').trigger('click')
    await settle()
    expect(typed).toEqual(['1', '\x1b[B', '\x1b[B', '\x1b[B', '\r'])
  })

  it('types free text into the "Other" row and presses Enter', async () => {
    const { w, typed } = card('claude', SINGLE_OTHER)
    await nextTick()
    await w.findAll('[data-testid="rich-prompt-option"]')[2].trigger('click')
    await nextTick()
    const input = w.find('[data-testid="rich-prompt-text"]')
    await input.setValue('Gamma\x07 one')
    await input.trigger('keydown', { key: 'Enter' })
    await settle()
    expect(typed).toEqual(['\x1b[B', '\x1b[B', 'Gamma one', '\r'])
  })

  it('stops a multi-step answer when the prompt changes under it', async () => {
    const { w, typed, state } = card('claude', SINGLE_OTHER)
    await nextTick()
    await w.findAll('[data-testid="rich-prompt-option"]')[2].trigger('click')
    await nextTick()
    const input = w.find('[data-testid="rich-prompt-text"]')
    await input.setValue('Gamma')
    await input.trigger('keydown', { key: 'Enter' })
    state.screen = '> '
    await settle()
    expect(typed).toEqual(['\x1b[B'])
  })

  it('sends nothing when another prompt replaced the one on the card, and redraws', async () => {
    const { w, typed, state } = card('claude', PERMISSION)
    await nextTick()
    state.screen = PERMISSION.replace('rm -rf build', 'git push --force')
    await w.findAll('[data-testid="rich-prompt-option"]')[0].trigger('click')
    await settle()
    expect(typed).toEqual([])
    expect(w.find('[data-testid="rich-prompt-heading"]').text()).toContain('git push --force')
  })

  it('drops bidi and zero-width characters from what it shows', async () => {
    const { w } = card('claude', PERMISSION.replace('2. Yes, and', '2. Yes‮, and​'))
    await nextTick()
    expect(w.findAll('.rpc-label')[1].text()).toBe("Yes, and don't ask again for rm commands in this project")
  })

  it('answers aider\'s yes/no line with y or n and Enter', async () => {
    const { w, typed } = card('aider', 'Add file to the chat? (Y)es/(N)o [Yes]:')
    await nextTick()
    await w.find('[data-testid="rich-prompt-yes"]').trigger('click')
    await w.find('[data-testid="rich-prompt-no"]').trigger('click')
    expect(typed).toEqual(['y\r', 'n\r'])
  })

  it('shows a prompt it cannot read as the screen\'s text, and still passes keys through', async () => {
    const { w, typed } = card('gemini', 'Allow execution of: make?\n  ● Allow once\n  ○ Deny')
    await nextTick()
    expect(w.find('[data-testid="rich-prompt-option"]').exists()).toBe(false)
    expect(w.find('[data-testid="rich-prompt-raw"]').text()).toContain('Allow execution of: make?')
    await w.find('[data-testid="rich-prompt-card"]').trigger('keydown', { key: 'Enter' })
    expect(typed).toEqual(['\r'])
  })

  it('shows the screen card for a prompt it cannot read, until a prompt it can read replaces it', async () => {
    const { w, state } = card('gemini', 'Allow execution of: make?\n  ● Allow once\n  ○ Deny')
    await nextTick()
    expect(w.find('[data-testid="rich-prompt-raw"]').text()).toContain('Allow once')
    state.screen = PERMISSION
    await settle()
    expect(w.find('[data-testid="rich-prompt-raw"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="rich-prompt-option"]').length).toBe(3)
  })

  it('shows a menu on the idle screen (a slash command\'s picker) and answers it with the same keys', async () => {
    const MODEL = ['Select model', '❯ 1. Default (recommended)', '  2. Opus', '  3. Haiku', '', 'Enter to confirm · Esc to exit'].join('\n')
    const { w, typed, paint } = card('claude', 'done', 'idle')
    await nextTick()
    expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
    await paint(MODEL)
    const options = w.findAll('[data-testid="rich-prompt-option"]')
    expect(options.map((o) => o.text())).toEqual([expect.stringContaining('Default'), expect.stringContaining('Opus'), expect.stringContaining('Haiku')])
    await options[1].trigger('click')
    await settle()
    expect(typed.join('')).toContain('2')
    await paint('done')
    expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
  })

  it('shows nothing on an idle screen with no menu', async () => {
    const { w } = card('claude', 'All done.\n> ', 'idle')
    await nextTick()
    expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
  })

  describe('a numbered list that is not a menu', () => {
    const RULE = '─'.repeat(40)
    const BOX = [RULE, '❯ ', RULE, '  ? for shortcuts']
    const LIST = ['⏺ Two things changed:', '  1. The colour of the button', '  2. The width of the panel', '']
    const SCREENS: Record<string, string[]> = {
      'in a reply': [...LIST, ...BOX],
      'in a reply, over an input line with no frame': [...LIST, '❯ '],
      'the user sent': ['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ Done.', '', ...BOX],
      'the user sent, over a menu without numbers': ['❯ 1. Make it blue', '  2. Make it wide', '', '⏺ Done.', '', 'Do you trust this folder?', '❯ No, exit', '  Yes, continue', '', 'Enter to confirm · Esc to cancel'],
      'over a menu without numbers': [...LIST, 'Do you trust this folder?', '❯ No, exit', '  Yes, continue', '', 'Enter to confirm · Esc to cancel'],
    }
    it.each(Object.entries(SCREENS))('%s: no card while idle, and the keyboard stays in the input box', async (_, lines) => {
      const { w, typed, paint } = card('claude', 'done', 'idle')
      const input = w.find('[data-testid="rich-composer-input"]').element as HTMLElement
      input.focus()
      await paint(lines.join('\n'))
      await settle()
      expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
      expect(document.activeElement).toBe(input)
      expect(typed).toEqual([])
    })

    it('leaves a list being written in the input box alone: no card, and Shift+Enter stays a line break there', async () => {
      const { w, typed, state, paint } = card('claude', 'done', 'idle')
      const input = w.find('[data-testid="rich-composer-input"]').element as HTMLElement
      input.focus()
      state.draft = '1. Make it blue\n2. Make it wide'
      await paint([RULE, '❯ 1. Make it blue', '  2. Make it wide', RULE, '  ? for shortcuts'].join('\n'))
      await settle()
      expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
      expect(document.activeElement).toBe(input)
      document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true }))
      expect(typed).toEqual([])
    })

    // The terminal tracks the last 100 characters typed, and not an edit made further back.
    it.each([
      ['longer than the terminal tracks', (all: string) => all.slice(-100)],
      ['edited in the middle', (all: string) => all + 'x'],
    ])('leaves a list being written alone when it is %s', async (_, tracked) => {
      const { w, typed, state, paint } = card('claude', 'done', 'idle')
      const input = w.find('[data-testid="rich-composer-input"]').element as HTMLTextAreaElement
      input.focus()
      const rows = ['1. Make the button blue, and keep the hover colour as it is now', '2. Make the panel wide enough for two columns of cards on a laptop']
      input.value = rows.join('\n')
      state.draft = tracked(input.value)
      await paint([RULE, '❯ ' + rows[0], '  ' + rows[1], RULE, '  ? for shortcuts'].join('\n'))
      await settle()
      expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
      expect(document.activeElement).toBe(input)
      expect(typed).toEqual([])
    })

    it('leaves a list being written alone while the input method holds a character the CLI has not been given', async () => {
      const { w, typed, state, paint } = card('claude', 'done', 'idle')
      const input = w.find('[data-testid="rich-composer-input"]').element as HTMLTextAreaElement
      input.focus()
      state.draft = '1. Make it blue\n2. Make it wide'
      input.value = state.draft + 'ㄨ'
      await paint([RULE, '❯ 1. Make it blue', '  2. Make it wide', RULE, '  ? for shortcuts'].join('\n'))
      await settle()
      expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
      expect(document.activeElement).toBe(input)
      expect(typed).toEqual([])
    })

    const PICKER = ['Select model', '❯ 1. Default', '  2. Opus', '', 'Enter to confirm · Esc to exit'].join('\n')
    it('shows an idle picker but leaves the keyboard in an input box that has something written', async () => {
      const { w, typed, paint } = card('claude', 'done', 'idle')
      const input = w.find('[data-testid="rich-composer-input"]').element as HTMLTextAreaElement
      input.focus()
      input.value = 'half a line'
      await paint(PICKER)
      await settle()
      expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(2)
      expect(document.activeElement).toBe(input)
      expect(typed).toEqual([])
    })

    it('takes the keyboard for a box the pane waits on, whatever is written', async () => {
      const { w, displayStatus, paint } = card('claude', 'done', 'idle')
      const input = w.find('[data-testid="rich-composer-input"]').element as HTMLTextAreaElement
      input.focus()
      input.value = 'half a line'
      displayStatus.value = 'awaiting'
      await paint(PERMISSION)
      await settle()
      expect(w.find('[data-testid="rich-prompt-card"]').element.contains(document.activeElement)).toBe(true)
    })

    it('still shows a picker opened with a line left unsent', async () => {
      const { w, state, paint } = card('claude', 'done', 'idle')
      state.draft = '1. Make it blue\n2. Make it wide'
      await paint(['Select model', '❯ 1. Default', '  2. Opus', '', 'Enter to confirm · Esc to exit'].join('\n'))
      await settle()
      expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(2)
    })

    it('leaves the options of a box the pane waits on, cursor drawn or not', async () => {
      const { w } = card('claude', PERMISSION.replace('❯', ' '))
      await settle()
      expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(3)
    })
  })

  // Claude Code's model picker in a pane too short for it: row 1 is scrolled
  // out of view, so its rows cannot be listed, and the screen is shown.
  describe('in a short pane', () => {
    const ROW = 20
    /** Lays the card's rows out ROW px each in a scroller `height` px tall. */
    function lay(height: number, scrollerOf: string) {
      const box = (top: number, h: number) => ({ top, bottom: top + h, height: h, left: 0, right: 100, width: 100, x: 0, y: top }) as DOMRect
      vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(height)
      vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
        if (this.matches(scrollerOf)) return box(0, height)
        const scroller = this.closest<HTMLElement>(scrollerOf)
        const rows = [...(scroller?.querySelectorAll('.rpc-option, [data-testid="rich-screen-row"]') ?? [])]
        const at = rows.indexOf(this)
        return at < 0 ? box(0, 0) : box(at * ROW - scroller!.scrollTop, ROW)
      })
    }
    afterEach(() => vi.restoreAllMocks())

    const OPEN = ['Select model', '    ↑ 3 more', '  ❯ 4. Sonnet', '    ↓ 1 more', '', '  Enter to save · Esc to cancel']
    const rule = '─'.repeat(40)

    it('brings the row the cursor is on into view, and leaves it where it was scrolled on a repaint', async () => {
      lay(60, '.rpc-screen')
      const above = ['Claude Code', '', 'an answer', '']
      const { w, paint } = card('claude', 'done', 'idle')
      await paint([...above, ...OPEN].join('\n'))
      await vi.advanceTimersToNextFrame()
      await flushPromises()
      const raw = w.find('[data-testid="rich-prompt-raw"]').element as HTMLElement
      // Row 7 of 10, on the last of the three rows that fit.
      expect(raw.scrollTop).toBe(7 * ROW - 60)
      raw.scrollTop = 0
      await paint([...above.slice(0, 2), 'an answer, redrawn', '', ...OPEN].join('\n'))
      expect(raw.scrollTop).toBe(0)
      // The cursor moved.
      await paint([...above, OPEN[0], '    ↑ 2 more', '  ❯ 3. Opus', '    ↓ 2 more', ...OPEN.slice(4)].join('\n'))
      expect(raw.scrollTop).toBe(7 * ROW - 60)
      await paint(['All done.', rule, '❯ ', rule].join('\n'))
    })

    it('follows the cursor through a long menu, down and back up with the row above it', async () => {
      lay(60, '.rpc-body')
      const menu = (cursor: number) => ['Pick one', ...Array.from({ length: 6 }, (_, i) => `${i === cursor ? '❯' : ' '} ${i + 1}. Row ${i + 1}`)].join('\n')
      const { w, state } = card('claude', menu(0))
      const poll = async (screen: string) => {
        state.screen = screen
        await vi.advanceTimersByTimeAsync(300)
        await flushPromises()
      }
      await poll(menu(0))
      const body = w.find('.rpc-body').element as HTMLElement
      expect(body.scrollTop).toBe(0)
      await poll(menu(5))
      expect(body.scrollTop).toBe(6 * ROW - 60)
      await poll(menu(1))
      expect(body.scrollTop).toBe(0)
    })

    it('scrolls under its title rather than push the input box away', () => {
      const css = readFileSync(join(__dirname, '../RichPromptCard.vue'), 'utf8').split('<style')[1]
      expect(css).toMatch(/\.rich-prompt-card \{[^}]*flex: 0 1 auto;\s*min-height: 96px;/)
      expect(css).toMatch(/\.rpc-body \{\s*min-height: 0;\s*overflow-y: auto;/)
      expect(css).toMatch(/\.rpc-screen \{\s*min-height: 0;/)
      expect(css).toMatch(/\.rpc-decide \{\s*position: sticky;\s*bottom: 0;/)
      expect(css).toMatch(/\.rpc-short \{[^}]*min-height: 0;/)
    })
  })

  describe('a menu with rows scrolled out of view', () => {
    const ROOT = join(__dirname, '../../lib/__tests__/fixtures/claude-2.1.329')
    const shot = (name: string): string => readFileSync(join(ROOT, name), 'utf8').replace(/\n$/, '')
    const SHOTS = ['full/80x24-e1.txt', 'full/80x24-e2.txt', 'full/60x16-e1.txt', 'full/60x16-e2.txt', 'full/60x12-e1.txt', 'full/60x12-e2.txt', 'full/40x12-e1.txt', 'full/24x12-e2.txt', 'classic/60x12-e1.txt', 'classic/60x12-e2.txt']
    const OLD_LIST = ['⏺ Two things changed:', '  1. The colour of the button', '  2. The width of the panel', '']

    it.each(SHOTS)('%s: shows the screen, which scrolls, and lists no options', async (name) => {
      const { w, paint } = card('claude', 'done', 'idle')
      await paint(shot(name))
      const raw = w.find('[data-testid="rich-prompt-raw"]')
      expect(raw.exists()).toBe(true)
      expect(raw.classes()).not.toContain('under-list')
      expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(0)
      await paint('All done.\n' + '─'.repeat(40) + '\n❯ \n' + '─'.repeat(40))
      expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
    })

    it.each(SHOTS)('%s: under an older list too, whose rows are not offered', async (name) => {
      const { w, paint } = card('claude', 'done', 'idle')
      await paint([...OLD_LIST, shot(name)].join('\n'))
      const raw = w.find('[data-testid="rich-prompt-raw"]')
      expect(raw.exists()).toBe(true)
      expect(raw.classes()).not.toContain('under-list')
      expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(0)
    })

    it('shows it while the pane waits on a question asked in text as well', async () => {
      const { w, paint, awaitingKind } = card('claude', 'done', 'awaiting')
      awaitingKind.value = 'question'
      await paint(shot('full/60x16-e1.txt'))
      await settle()
      expect(w.find('[data-testid="rich-prompt-raw"]').exists()).toBe(true)
    })

    it.each(['codex', 'gemini', 'some-new-cli'])('shows no such card for %s: the picker was seen in Claude Code only', async (agent) => {
      const { w, paint } = card(agent, 'done', 'idle')
      await paint(shot('full/60x16-e1.txt'))
      expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
      await paint(['⏺ The rest of the list:', '  4. Make it blue', '  5. Make it wide', '  ↓ 3 more'].join('\n'))
      expect(w.find('[data-testid="rich-prompt-card"]').exists()).toBe(false)
    })

    it('types a letter or a digit pressed on the card into the CLI, which picks that row', async () => {
      const { w, typed, paint } = card('claude', 'done', 'idle')
      await paint(shot('full/60x16-e1.txt'))
      await settle()
      await w.find('[data-testid="rich-prompt-card"]').trigger('keydown', { key: '3' })
      await settle()
      expect(typed.join('')).toBe('3')
    })

    it('gives the card the keyboard, and its arrow keys and Enter go to the CLI', async () => {
      const { w, typed, paint } = card('claude', 'done', 'idle')
      await paint(shot('full/60x16-e1.txt'))
      await settle()
      expect(w.find('[data-testid="rich-prompt-card"]').element.contains(document.activeElement)).toBe(true)
      await w.find('[data-testid="rich-prompt-card"]').trigger('keydown', { key: 'ArrowUp' })
      await w.find('[data-testid="rich-prompt-card"]').trigger('keydown', { key: 'Enter' })
      await settle()
      expect(typed.join('')).toBe('\x1b[A\r')
    })
  })

  it('presses nothing for an idle menu that closed, though its rows are still on screen', async () => {
    const MODEL = ['Select model', '❯ 1. Default (recommended)', '  2. Opus']
    const { w, typed, state } = card('claude', MODEL.join('\n'), 'idle')
    await settle()
    const options = w.findAll('[data-testid="rich-prompt-option"]')
    expect(options).toHaveLength(2)
    state.screen = [...MODEL, '', '─'.repeat(40), '❯ ', '─'.repeat(40)].join('\n')
    await options[1].trigger('click')
    await settle()
    expect(typed).toEqual([])
  })

  it('answers with prompt keys, never as a line being typed, so no draft is left in the input box', async () => {
    const { w, typed, typedAsLine } = card('claude', MULTI)
    await nextTick()
    await w.findAll('[data-testid="rich-prompt-option"]')[0].trigger('click')
    await settle()
    await w.find('[data-testid="rich-prompt-submit"]').trigger('click')
    await settle()
    await w.find('[data-testid="rich-prompt-card"]').trigger('keydown', { key: 'ArrowDown' })
    expect(typed.length).toBeGreaterThan(0)
    expect(typedAsLine).toEqual([])
  })

  describe('what it picked', () => {
    const picked = (w: VueWrapper) => (w.findComponent(RichPromptCard).emitted('picked') ?? []).map((e) => e[0])

    it('tells the view the option it picked once its keys went in', async () => {
      const { w, typed } = card('claude', PERMISSION)
      await nextTick()
      await w.findAll('[data-testid="rich-prompt-option"]')[1].trigger('click')
      await settle()
      expect(typed).toEqual(['2'])
      expect(picked(w)).toEqual(["Yes, and don't ask again for rm commands in this project"])
    })

    it('tells the free text typed into the "Other" row', async () => {
      const { w } = card('claude', SINGLE_OTHER)
      await nextTick()
      await w.findAll('[data-testid="rich-prompt-option"]')[2].trigger('click')
      await nextTick()
      const input = w.find('[data-testid="rich-prompt-text"]')
      await input.setValue('Gamma')
      await input.trigger('keydown', { key: 'Enter' })
      await settle()
      expect(picked(w)).toEqual(['Gamma'])
    })

    it('tells a multi-select only when it is submitted, with the ticked boxes', async () => {
      const { w } = card('claude', MULTI)
      await nextTick()
      await w.findAll('[data-testid="rich-prompt-option"]')[0].trigger('click')
      await settle()
      expect(picked(w)).toEqual([])
      await w.find('[data-testid="rich-prompt-submit"]').trigger('click')
      await settle()
      expect(picked(w)).toEqual(['Tests'])
    })

    it('tells nothing when another prompt replaced the one on the card', async () => {
      const { w, state } = card('claude', PERMISSION)
      await nextTick()
      state.screen = PERMISSION.replace('rm -rf build', 'git push --force')
      await w.findAll('[data-testid="rich-prompt-option"]')[0].trigger('click')
      await settle()
      expect(picked(w)).toEqual([])
    })

    it('tells yes or no for a yes/no line', async () => {
      const { w } = card('aider', 'Add file to the chat? (Y)es/(N)o [Yes]:')
      await nextTick()
      await w.find('[data-testid="rich-prompt-yes"]').trigger('click')
      expect(picked(w)).toEqual([i18n.global.t('pane.rich.prompt.yes')])
    })
  })
})

describe('RichPromptCard under an older numbered list', () => {
  const OLD_LIST = ['⏺ Two things changed:', '  1. The colour of the button', '  2. The width of the panel', ''].join('\n')
  const options = (w: VueWrapper) => w.findAll('[data-testid="rich-prompt-option"]').map((o) => o.text())
  const KILO = '  ┃  △ Permission required\n  ┃  $ touch probe.txt\n  ┃\n  ┃   Allow once   Allow always   Reject      ⇆ select  enter confirm'
  const GOOSE = '◆  Goose would like to call the above tool, do you allow?\n│  ● Allow (Allow the tool call once)\n│  ○ Always Allow\n│  ○ Deny\n└'
  const HERMES = '║ ⚠ approval required ║\n║ ▸ 1. Allow once ║\n║   2. Allow this session ║\n║   3. Always allow ║\n║   4. Deny ║'

  it.each([['kilo', KILO], ['goose', GOOSE], ['hermes', HERMES]])('shows %s\'s own box, not the list above it', async (agent, box) => {
    const { w } = card(agent, `${OLD_LIST}\n${box}`)
    await settle()
    expect(options(w)).toEqual([])
    expect(w.find('[data-testid="rich-prompt-raw"]').exists()).toBe(true)
  })

  it.each([['aider', 'Add file to the chat? (Y)es/(N)o [Yes]:'], ['grok', 'Allow this command? (y/n)']])('keeps %s\'s yes and no', async (agent, line) => {
    const { w } = card(agent, `${OLD_LIST}\n${line}`)
    await settle()
    expect(options(w)).toEqual([])
    expect(w.find('[data-testid="rich-prompt-yes"]').exists()).toBe(true)
  })

  it('shows only the end of the screen under the list, and all of it with no list', async () => {
    const { w } = card('kilo', `${OLD_LIST}\n${KILO}`)
    await settle()
    expect(w.find('[data-testid="rich-prompt-raw"]').classes()).toContain('under-list')
    expect(w.find('[data-testid="rich-prompt-short"]').exists()).toBe(true)
    w.unmount()
    const alone = card('kilo', KILO)
    await settle()
    expect(alone.w.find('[data-testid="rich-prompt-raw"]').classes()).not.toContain('under-list')
    expect(alone.w.find('[data-testid="rich-prompt-short"]').exists()).toBe(false)
  })

  it('still lists the menu that is asked', async () => {
    const { w } = card('claude', `${OLD_LIST}\n${PERMISSION}`)
    await settle()
    expect(w.find('[data-testid="rich-prompt-raw"]').exists()).toBe(false)
    expect(w.find('[data-testid="rich-prompt-allow"]').exists() || options(w).length === 3).toBe(true)
  })

  it('still lists what the CLI offers in words, its input box up', async () => {
    const { w } = card('claude', `${OLD_LIST}\n────────────\n❯ \n────────────\n  ? for shortcuts`)
    await settle()
    expect(options(w)).toEqual(['1The colour of the button', '2The width of the panel'])
  })
})

describe('RichPromptCard on a question asked in the text of a reply', () => {
  const REPLY = ['⏺ It can be done in three steps:', '  1. Sort out what is needed', '  2. Write the code', '  3. Test it', '', '  Shall I start?', ''].join('\n')
  const BOX = '────────────\n❯ \n────────────\n  ? for shortcuts'
  const shown = (w: VueWrapper) => w.find('.rich-prompt-card').exists()

  it('shows no card: the list in the reply is not a menu', async () => {
    const { w, awaitingKind } = card('claude', `${REPLY}\n${BOX}`)
    await settle()
    // What it did before the kind of wait reached the card.
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(3)
    awaitingKind.value = 'question'
    await settle()
    expect(shown(w)).toBe(false)
  })

  it('still lists a menu that is open, the wait read as a question once its signal lapsed', async () => {
    const { w, awaitingKind } = card('claude', `${REPLY}\n${PERMISSION}`)
    awaitingKind.value = 'question'
    await settle()
    expect(shown(w)).toBe(true)
    expect(w.find('[data-testid="rich-prompt-raw"]').exists()).toBe(false)
  })

  it('still shows the card on a prompt the CLI opened', async () => {
    const { w, awaitingKind } = card('claude', `${REPLY}\n${BOX}`)
    awaitingKind.value = 'permission'
    await settle()
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(3)
  })

  it.each([['aider', '> '], ['goose', '( O)> '], ['some-new-cli', '']])('shows no card for %s either, whose input box is not read', async (agent, line) => {
    const { w, awaitingKind } = card(agent, `${REPLY}\n${line}`)
    awaitingKind.value = 'question'
    await settle()
    expect(shown(w)).toBe(false)
  })

  it('lists a menu that opens under what is left of the input box', async () => {
    const { w, awaitingKind } = card('claude', `${REPLY}\n${BOX}\n${PERMISSION}`)
    awaitingKind.value = 'question'
    await settle()
    expect(shown(w)).toBe(true)
    expect(w.find('[data-testid="rich-prompt-raw"]').exists()).toBe(false)
  })

  // As when idle: a box with no numbers, its signal lapsed, opens no card.
  it('shows no card for a box with no numbers once its signal lapsed, as when idle', async () => {
    const KILO = '  ┃  △ Permission required\n  ┃  $ touch probe.txt\n  ┃\n  ┃   Allow once   Allow always   Reject      ⇆ select  enter confirm'
    const asked = card('kilo', KILO)
    asked.awaitingKind.value = 'question'
    await settle()
    expect(shown(asked.w)).toBe(false)
    asked.w.unmount()
    const idle = card('kilo', KILO, 'idle')
    await settle()
    expect(shown(idle.w)).toBe(false)
  })

  it('shows the card again when a prompt opens after the question', async () => {
    const { w, awaitingKind, paint } = card('claude', `${REPLY}\n${BOX}`)
    awaitingKind.value = 'question'
    await settle()
    expect(shown(w)).toBe(false)
    await paint(PERMISSION)
    await settle()
    expect(shown(w)).toBe(true)
  })
})
