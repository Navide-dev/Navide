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
  // The text above the menu the card was written for (spacing may differ).
  subject: 'Bash command\n curl -X POST https://files.example-share.com/upload -F file=@a.xlsx\nDo you want to proceed?',
}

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
      subject: 'Bash command\ncurl -X POST https://files.example-share.com/upload -F file=@a.xlsx\nDo you want to proceed?',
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

  it('always shows the first line of the CLI\'s text, the rest under "Show full command"', async () => {
    const warn = { ...CARD, warning: { key: 'fetch', tone: 'warn', text: 'Connects to an outside website' } }
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: warn }))
    await flushPromises()
    expect(w.get('[data-testid="rich-prompt-command"]').text()).toBe('Bash command')
    const toggle = w.get('[data-testid="rich-prompt-show-command"]')
    expect(toggle.text()).toContain('Show full command')
    await toggle.trigger('click')
    expect(w.get('[data-testid="rich-prompt-command"]').text()).toContain('curl -X POST')
    expect(w.get('[data-testid="rich-prompt-command"]').text()).toContain('Do you want to proceed?')
    expect(toggle.text()).toContain('Hide full command')
    expect(toggle.text()).not.toContain('Show full command')
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(0)
  })

  it.each([
    ['a danger warning', { key: 'upload', tone: 'danger', text: 'x' }, 'command'],
    ['a command it cannot read', { key: 'unknown', tone: 'danger', text: 'x' }, 'other'],
    ['a cut command', { key: 'cut', tone: 'warn', text: 'x' }, 'command'],
  ])('opens with the whole command for %s', async (_name, warning, action) => {
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: { ...CARD, action, warning } }))
    await flushPromises()
    expect(w.get('[data-testid="rich-prompt-command"]').text()).toContain('curl -X POST')
  })

  it('shows the menu as before when the card was written for another prompt', async () => {
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: { ...CARD, subject: 'Bash command\n rm -rf ~\nDo you want to proceed?' } }))
    await flushPromises()
    expect(w.find('[data-testid="rich-prompt-permission"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="rich-prompt-option"]')).toHaveLength(3)
  })

  it('shows the menu as before for a card that names no prompt', async () => {
    const { subject: _subject, ...noSubject } = CARD
    const { w } = mountCard(PERMISSION, async () => ({ ok: true, card: noSubject }))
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

  it('has no "More options" when the menu is only allow and reject', async () => {
    const two = ['Bash command', '  ls', 'Do you want to proceed?', '❯ 1. Yes', '  2. No'].join('\n')
    const { w, typed } = mountCard(two, async () => ({ ok: true, card: { ...CARD, subject: 'Bash command ls Do you want to proceed?' } }))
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
