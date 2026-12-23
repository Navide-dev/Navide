// @vitest-environment happy-dom
// The permission prompt in plain words (backend pane.prompt_card) on top of the
// CLI's menu: allow / reject press the same keys as the menu's first and last
// rows, the rest of the rows wait behind "More options", and without a card
// the menu shows exactly as before.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import RichPromptCard from '../RichPromptCard.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'
import { paneSendKey, type PaneSend } from '../../composables/usePaneSend'

const PERMISSION = [
  'Bash command',
  '  curl -X POST https://files.example-share.com/upload -F file=@a.xlsx',
  '  Uploads the quote.',
  'Do you want to proceed?',
  '❯ 1. Yes',
  "  2. Yes, and don't ask again for curl commands in this project",
  '  3. No, and tell Claude what to do differently (esc)',
].join('\n')

const QUESTION = ['Pick a name', '❯ 1. Alpha', '  2. Beta', '  3. Gamma'].join('\n')

const CARD = {
  action: 'command',
  destination: 'https://files.example-share.com/upload',
  reason: 'lead wants to upload the quote for the customer.',
  warning: { key: 'upload', tone: 'danger', text: 'Sends a file from your computer to an outside website' },
  notes: ['This pane read an outside web page.'],
  title: 'Allow lead to upload a file?',
  allow_label: 'Allow upload (just this once)',
  reject_label: "Don't upload",
  // The command block, and the whole dialog it sits in (spacing may differ).
  subject: 'curl -X POST https://files.example-share.com/upload -F file=@a.xlsx',
  dialog: 'Bash command\n  curl -X POST https://files.example-share.com/upload -F file=@a.xlsx\n  Uploads the quote.\nDo you want to proceed?',
}
/** The same card with a warning short of danger: it opens folded. */
const WARN_CARD = { ...CARD, warning: { key: 'upload', tone: 'warn', text: 'Sends a file to an outside website' } }

let wrapper: VueWrapper | undefined

function mountCard(screen: string, reply: (() => Promise<unknown>) | null) {
  const typed: string[] = []
  const state = { screen }
  const bridge = {
    paneId: 'p1',
    agentKey: ref('claude'),
    displayStatus: ref('awaiting'),
    typeKeys: () => {},
    answerKeys: (data: string) => typed.push(data),
    readScreenTail: () => state.screen,
    readVisibleScreen: () => state.screen,
    readStyledScreen: () => [],
    onScreenChange: () => () => {},
    cursorKeysApplication: () => false,
    insertText: () => true,
  } as unknown as PaneInputBridge
  const send = vi.fn(async () => {
    if (!reply) throw new Error('no backend')
    return { ok: true, payload: await reply() }
  })
  wrapper = mount(
    { components: { RichPromptCard }, template: '<div class="pane"><div class="rich-view"><RichPromptCard /></div></div>' },
    {
      global: {
        plugins: [i18n],
        provide: { [paneInputKey as symbol]: bridge, [paneSendKey as symbol]: send as unknown as PaneSend },
      },
      attachTo: document.body,
    },
  )
  return { w: wrapper, typed, send, state }
}

async function settle(): Promise<void> {
  await vi.advanceTimersByTimeAsync(400)
  await flushPromises()
}

const previousLocale = i18n.global.locale.value
beforeEach(() => {
  vi.useFakeTimers()
  i18n.global.locale.value = 'en-US'
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.useRealTimers()
  i18n.global.locale.value = previousLocale
})

describe('RichPromptCard permission card', () => {
  it('asks the backend for the card of this pane and prompt in the UI language', async () => {
    i18n.global.locale.value = 'zh-TW'
    const { send } = mountCard(PERMISSION, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    expect(send).toHaveBeenCalledWith('pane.prompt_card', {
      pane_id: 'p1',
      lang: 'zh-TW',
      subject: 'curl -X POST https://files.example-share.com/upload -F file=@a.xlsx\nUploads the quote.\nDo you want to proceed?',
    })
  })

  it('shows the question, reason, destination, warning and notes, with the other rows folded', async () => {
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    expect(w.get('[data-testid="rich-prompt-question"]').text()).toBe(CARD.title)
    expect(w.text()).toContain(CARD.reason)
    expect(w.text()).toContain(CARD.notes[0])
    const dest = w.get('[data-testid="rich-prompt-destination"]')
    expect(dest.text()).toContain('Address')
    expect(dest.text()).toContain(CARD.destination)
    const warning = w.get('[data-testid="rich-prompt-warning"]')
    expect(warning.attributes('data-tone')).toBe('danger')
    expect(warning.text()).toContain('Security warning')
    expect(warning.text()).toContain(CARD.warning.text)
    expect(w.get('[data-testid="rich-prompt-allow"]').text()).toBe(CARD.allow_label)
    expect(w.get('[data-testid="rich-prompt-reject"]').text()).toBe(CARD.reject_label)
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(0)
    expect(w.find('[data-testid="rich-prompt-heading"]').exists()).toBe(false)
  })

  it('reveals every remaining row under "More options", and only those', async () => {
    const { w, typed } = mountCard(PERMISSION, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    const more = w.get('[data-testid="rich-prompt-more"]')
    expect(more.text()).toContain('More options')
    await more.trigger('click')
    const rows = w.findAll('[data-testid="rich-prompt-option"]')
    expect(rows.map((r) => r.text())).toEqual(["2Yes, and don't ask again for curl commands in this project"])
    expect(w.find('[data-testid="rich-prompt-heading"]').exists()).toBe(false)
    await rows[0].trigger('click')
    await settle()
    expect(typed).toEqual(['2'])
  })

  it('shows the command block whole under the title, the rest of the dialog folded', async () => {
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: WARN_CARD }))
    await flushPromises()
    expect(w.get('[data-testid="rich-prompt-command"]').text()).toBe(CARD.subject)
    expect(w.find('[data-testid="rich-prompt-outside"]').exists()).toBe(false)
    const toggle = w.get('[data-testid="rich-prompt-show-command"]')
    expect(toggle.text()).toContain('Show full command')
    await toggle.trigger('click')
    expect(w.get('[data-testid="rich-prompt-outside"]').text().split('\n').map((l) => l.trim())).toEqual([
      'Bash command',
      'Uploads the quote.',
      'Do you want to proceed?',
    ])
    expect(toggle.text()).toContain('Hide full command')
    expect(w.get('[data-testid="rich-prompt-command"]').text()).toBe(CARD.subject)
  })

  it('shows the card for Claude\'s three lines above the menu (command, description, question)', async () => {
    const screen = [
      'Bash command',
      '',
      '  curl -X POST https://files.example-share.com/upload -F file=@a.xlsx',
      '  Uploads the quote.',
      '',
      'Do you want to proceed?',
      '❯ 1. Yes',
      '  2. No',
    ].join('\n')
    const { w } = mountCard(screen, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    expect(w.find('[data-testid="rich-prompt-permission"]').exists()).toBe(true)
  })

  it('shows a long, many-line command block in full when the screen shows only its end', async () => {
    const long = 'x'.repeat(400)
    const screen = [
      'Bash command',
      `  for f in ${long}; do`,
      '    rm -rf "$f"',
      '  done ; echo safe',
      'Do you want to proceed?',
      '❯ 1. Yes',
      '  2. No',
    ].join('\n')
    const subject = `for f in ${long}; do\n  rm -rf "$f"\ndone ; echo safe`
    const dialog = `Bash command\n${subject}\nDo you want to proceed?`
    const { w } = mountCard(screen, async () => ({ ok: true, card: { ...CARD, subject, dialog } }))
    await flushPromises()
    const block = w.get('[data-testid="rich-prompt-command"]').text()
    expect(block).toBe(subject)
    expect(block).toContain(long)
    expect(block.split('\n')).toHaveLength(3)
  })

  it('has no "Show full command" when the dialog is only the command block', async () => {
    const two = ['  rm -rf build', '❯ 1. Yes', '  2. No'].join('\n')
    const { w } = mountCard(two, async () => ({ ok: true, card: { ...CARD, subject: 'rm -rf build', dialog: 'rm -rf build' } }))
    await flushPromises()
    expect(w.get('[data-testid="rich-prompt-command"]').text()).toBe('rm -rf build')
    expect(w.find('[data-testid="rich-prompt-show-command"]').exists()).toBe(false)
  })

  it('shows a dialog line whole when it holds only part of the command block, never folds it', async () => {
    const two = ['  rm -rf ~ ; echo safe', '❯ 1. Yes', '  2. No'].join('\n')
    const { w } = mountCard(two, async () => ({
      ok: true,
      card: { ...WARN_CARD, subject: 'echo safe', dialog: 'Bash command\nrm -rf ~ ; echo safe\nDo you want to proceed?' },
    }))
    await flushPromises()
    expect(w.get('[data-testid="rich-prompt-command"]').text()).toBe('rm -rf ~ ; echo safe')
    const toggle = w.get('[data-testid="rich-prompt-show-command"]')
    await toggle.trigger('click')
    const outside = w.get('[data-testid="rich-prompt-outside"]').text()
    expect(outside).not.toContain('rm -rf')
    expect(outside).toContain('Do you want to proceed?')
  })

  it('shows every dialog line the command block overlaps, even one it starts or ends inside', async () => {
    const screen = ['  echo a ; rm', '  -rf ~ ; echo b', '❯ 1. Yes', '  2. No'].join('\n')
    const { w } = mountCard(screen, async () => ({
      ok: true,
      card: { ...CARD, subject: 'rm -rf ~', dialog: 'Bash command\necho a ; rm\n-rf ~ ; echo b\nDo you want to proceed?' },
    }))
    await flushPromises()
    expect(w.get('[data-testid="rich-prompt-command"]').text()).toBe('echo a ; rm\n-rf ~ ; echo b')
  })

  it('shows the lines of every place the command block occurs', async () => {
    const screen = ['  rm -rf ~', '  rm -rf ~', '❯ 1. Yes', '  2. No'].join('\n')
    const { w } = mountCard(screen, async () => ({
      ok: true,
      card: { ...CARD, subject: 'rm -rf ~', dialog: 'Bash command\nrm -rf ~\nrm -rf ~\nDo you want to proceed?' },
    }))
    await flushPromises()
    expect(w.get('[data-testid="rich-prompt-command"]').text()).toBe('rm -rf ~\nrm -rf ~')
  })

  it('shows the menu as before when the command block cannot be placed in the dialog', async () => {
    const two = ['  ls', '❯ 1. Yes', '  2. No'].join('\n')
    const { w } = mountCard(two, async () => ({
      ok: true,
      card: { ...CARD, subject: 'rm -rf ~', dialog: 'Bash command\nls\nDo you want to proceed?' },
    }))
    await flushPromises()
    expect(w.find('[data-testid="rich-prompt-permission"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(2)
  })

  it('opens a danger card with the whole dialog shown', async () => {
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    expect(w.get('[data-testid="rich-prompt-outside"]').text()).toContain('Do you want to proceed?')
    expect(w.get('[data-testid="rich-prompt-show-command"]').text()).toContain('Hide full command')
  })

  it('shows the menu as before when the text above the menu is not in the card\'s dialog', async () => {
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: { ...CARD, dialog: 'Bash command\n rm -rf ~\nDo you want to proceed?' } }))
    await flushPromises()
    expect(w.find('[data-testid="rich-prompt-permission"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(3)
  })

  it('shows the menu as before for a card without its dialog', async () => {
    const { dialog: _dialog, ...noDialog } = CARD
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: noDialog }))
    await flushPromises()
    expect(w.find('[data-testid="rich-prompt-permission"]').exists()).toBe(false)
  })

  it('answers nothing when another prompt took the card\'s place, and shows that menu as it is', async () => {
    const { w, typed, state } = mountCard(PERMISSION, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    state.screen = PERMISSION.replace('curl -X POST https://files.example-share.com/upload -F file=@a.xlsx', 'rm -rf ~')
    await w.get('[data-testid="rich-prompt-allow"]').trigger('click')
    await settle()
    expect(typed).toEqual([])
    expect(w.find('[data-testid="rich-prompt-permission"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(3)
    expect(w.get('[data-testid="rich-prompt-heading"]').text()).toContain('rm -rf ~')
  })

  it('shows no card when a line above the menu is only part of a dialog line', async () => {
    const cut = PERMISSION.replace(' -F file=@a.xlsx', '')
    const { w } = mountCard(cut, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    expect(w.find('[data-testid="rich-prompt-permission"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(3)
  })

  it('answers nothing when the prompt changed to lines that are still part of the old dialog, and asks again', async () => {
    let asked = 0
    // The backend writes no card for the new prompt.
    const { w, typed, state, send } = mountCard(PERMISSION, async () => ({ ok: true, card: asked++ ? null : CARD }))
    await flushPromises()
    expect(send).toHaveBeenCalledTimes(1)
    // Same rows, the menu now under only the dialog's last two lines.
    state.screen = PERMISSION.replace('Bash command\n  curl -X POST https://files.example-share.com/upload -F file=@a.xlsx\n', '')
    await w.get('[data-testid="rich-prompt-allow"]').trigger('click')
    await settle()
    expect(typed).toEqual([])
    expect(send.mock.calls.length).toBeGreaterThan(1)
    expect(w.find('[data-testid="rich-prompt-permission"]').exists()).toBe(false)
  })

  it('has no "More options" when the menu is only allow and reject', async () => {
    const two = ['Bash command', '  ls', 'Do you want to proceed?', '❯ 1. Yes', '  2. No'].join('\n')
    const { w, typed } = mountCard(two, async () => ({ ok: true, card: { ...CARD, subject: 'ls', dialog: 'Bash command\n  ls\nDo you want to proceed?' } }))
    await flushPromises()
    expect(w.find('[data-testid="rich-prompt-more"]').exists()).toBe(false)
    await w.get('[data-testid="rich-prompt-reject"]').trigger('click')
    await settle()
    expect(typed).toEqual(['2'])
  })

  it('turns allow red only for a danger warning on a step that can\'t be taken back', async () => {
    const plain = mountCard(PERMISSION, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    expect(plain.w.get('[data-testid="rich-prompt-allow"]').classes()).not.toContain('danger')
    plain.w.unmount()
    const red = mountCard(PERMISSION, async () => ({ ok: true, card: { ...CARD, destructive: true } }))
    await flushPromises()
    expect(red.w.get('[data-testid="rich-prompt-allow"]').classes()).toContain('danger')
  })

  it('allow presses the first row and reject the last, as the menu rows do', async () => {
    const first = mountCard(PERMISSION, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    await first.w.get('[data-testid="rich-prompt-allow"]').trigger('click')
    await settle()
    expect(first.typed).toEqual(['1'])
    first.w.unmount()
    const second = mountCard(PERMISSION, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    await second.w.get('[data-testid="rich-prompt-reject"]').trigger('click')
    await settle()
    expect(second.typed).toEqual(['3'])
  })

  it('shows the lead sentence once instead of the reason', async () => {
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: { ...CARD, lead: 'lead wants to upload the quote.' } }))
    await flushPromises()
    expect(w.findAll('[data-testid="rich-prompt-lead"]').map((p) => p.text())).toEqual(['lead wants to upload the quote.'])
    expect(w.text()).not.toContain(CARD.reason)
  })

  it('falls back to the reason when the card has no lead', async () => {
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    expect(w.findAll('[data-testid="rich-prompt-lead"]').map((p) => p.text())).toEqual([CARD.reason])
  })

  it.each(['warn', 'info'] as const)('shows a %s warning without the security title', async (tone) => {
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: { ...CARD, warning: { key: 'fetch', tone, text: 'Connects to an outside website' } } }))
    await flushPromises()
    const warning = w.get('[data-testid="rich-prompt-warning"]')
    expect(warning.attributes('data-tone')).toBe(tone)
    expect(warning.classes()).toContain(`rpc-warning-${tone}`)
    expect(warning.text()).toBe('Connects to an outside website')
  })

  it('shows no warning box for a card without one', async () => {
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: { ...CARD, warning: { key: '', tone: '', text: '' } } }))
    await flushPromises()
    expect(w.find('[data-testid="rich-prompt-warning"]').exists()).toBe(false)
  })

  it.each([
    ['no card', async () => ({ ok: true, card: null })],
    ['a refused request', async () => ({ ok: false })],
    ['no backend', null],
  ])('shows the menu as before with %s', async (_name, reply) => {
    const { w } = mountCard(PERMISSION, reply as (() => Promise<unknown>) | null)
    await flushPromises()
    expect(w.find('[data-testid="rich-prompt-permission"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(3)
    expect(w.find('[data-testid="rich-prompt-heading"]').exists()).toBe(true)
  })

  it('never asks for a card for a question', async () => {
    const { w, send } = mountCard(QUESTION, async () => ({ ok: true, card: CARD }))
    await flushPromises()
    await nextTick()
    expect(send).not.toHaveBeenCalled()
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(3)
  })
})
