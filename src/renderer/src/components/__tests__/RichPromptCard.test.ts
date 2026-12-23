// @vitest-environment happy-dom
// The Formatted view's prompt card: the CLI's waiting prompt as buttons that
// press exactly the keys Terminal would, and the screen's own text when the
// prompt can't be read (the screen card); a menu on the idle screen too.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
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
  const state = { screen }
  const listeners: Array<() => void> = []
  const displayStatus = ref(status)
  const bridge = {
    paneId: 'p1',
    agentKey: ref(agent),
    displayStatus,
    typeKeys: (data: string) => typedAsLine.push(data),
    answerKeys: (data: string) => typed.push(data),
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
  return { w: wrapper, typed, typedAsLine, state, displayStatus, paint }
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
