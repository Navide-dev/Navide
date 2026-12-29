// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createI18n } from 'vue-i18n'
import { afterEach, describe, expect, it, vi } from 'vitest'
import enUS from '../../i18n/locales/en-US.json'
import PaneDefaultAskDialog, { type PaneDefaultAsk } from '../PaneDefaultAskDialog.vue'

const CLAUDE: PaneDefaultAsk = { agentKey: 'claude', profileId: 'k1', name: 'Work key' }
// Only Claude Code is asked about today; the question takes a row per CLI.
const OTHER: PaneDefaultAsk = { agentKey: 'other', profileId: 'k2', name: 'Team key' }
const WORDS = { ...enUS, 'pane-default-ask': { ...enUS['pane-default-ask'], other: 'Other: {name}', 'other-keep': 'Keep', 'other-login': 'Sign in' } }

function open(answer = vi.fn(async () => true), asks = [CLAUDE]) {
  const i18n = createI18n({ legacy: false, locale: 'en-US', messages: { 'en-US': WORDS } })
  const wrapper = mount(PaneDefaultAskDialog, { props: { asks, answer }, global: { plugins: [i18n] }, attachTo: document.body })
  const press = async (id: string): Promise<void> => {
    document.querySelector<HTMLElement>(`[data-testid="pane-default-ask-${id}"]`)!.click()
    await flushPromises()
  }
  return { wrapper, answer, press }
}

afterEach(() => { document.body.innerHTML = '' })

describe('PaneDefaultAskDialog', () => {
  it('names the key and says new panes are billed by usage', () => {
    const { wrapper } = open()
    const text = document.querySelector('[data-testid="pane-default-ask-claude"]')!.textContent
    expect(text).toContain('Work key')
    expect(text).toContain('billed by usage')
    wrapper.unmount()
  })

  it('has a row for the CLIs asked about only', async () => {
    const rows = (): (string | undefined)[] => [...document.querySelectorAll<HTMLElement>('.ask')].map((e) => e.dataset.testid)
    const { wrapper, answer, press } = open()
    expect(rows()).toEqual(['pane-default-ask-claude'])
    await press('login')
    expect(answer.mock.calls).toEqual([[CLAUDE, false]])
    await wrapper.setProps({ asks: [CLAUDE, OTHER] })
    expect(rows()).toEqual(['pane-default-ask-claude', 'pane-default-ask-other'])
    wrapper.unmount()
  })

  it('has words and buttons for Claude Code in every language, and none for Codex', () => {
    const files = import.meta.glob<{ default: typeof enUS }>('../../i18n/locales/*.json', { eager: true })
    expect(Object.keys(files)).toHaveLength(11)
    for (const [file, { default: words }] of Object.entries(files)) {
      const ask = words['pane-default-ask']
      expect(ask.claude, file).toContain('{name}')
      expect(ask['claude-keep'] && ask['claude-login'], file).toBeTruthy()
      expect(JSON.stringify(ask), file).not.toMatch(/codex/i)
    }
  })

  it.each([['keep', true], ['login', false]] as const)('%s passes the answer on', async (button, keep) => {
    const { wrapper, answer, press } = open()
    await press(button)
    expect(answer.mock.calls).toEqual([[CLAUDE, keep]])
    wrapper.unmount()
  })

  it('says so when the answer could not be saved, and can be answered again', async () => {
    const { wrapper, answer, press } = open(vi.fn(async () => false))
    await press('keep')
    expect(document.querySelector('[role="alert"]')!.textContent).toBe(enUS['pane-default-ask'].failed)
    await press('keep')
    expect(answer).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('closing answers nothing', async () => {
    const { wrapper, answer, press } = open()
    await press('close')
    document.querySelector('[data-testid="pane-default-ask"]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close')).toHaveLength(2)
    expect(answer).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})

describe('PaneDefaultAskDialog: nothing is chosen by accident', () => {
  const dialog = (): HTMLElement => document.querySelector<HTMLElement>('[data-testid="pane-default-ask"]')!
  const key = (name: string): boolean => document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true }))

  it.each([['one row', [CLAUDE]], ['two rows', [CLAUDE, OTHER]]])('starts on the question itself, on no button (%s)', async (_what, asks) => {
    const { wrapper, answer } = open(undefined, asks)
    await flushPromises()
    expect(document.activeElement).toBe(dialog())
    // A key press does not click a button here: that none has the focus is what keeps it from answering.
    key('Enter')
    key(' ')
    await flushPromises()
    expect(answer).not.toHaveBeenCalled()
    expect(wrapper.emitted('close')).toBeUndefined()
    wrapper.unmount()
  })

  it('a click outside closes it as × does, one inside does not', async () => {
    const { wrapper, answer } = open()
    for (const inside of ['section', 'h2', '.ask', '.note']) dialog().querySelector<HTMLElement>(inside)!.click()
    expect(wrapper.emitted('close')).toBeUndefined()
    dialog().click()
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(answer).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('goes back to the question after an answer, and Esc still closes it', async () => {
    const { wrapper, answer } = open(undefined, [CLAUDE, OTHER])
    answer.mockImplementation(async () => { await wrapper.setProps({ asks: [OTHER] }); return true })
    const pressed = document.querySelector<HTMLElement>('[data-testid="pane-default-ask-claude"] [data-testid="pane-default-ask-login"]')!
    await flushPromises() // the focus it takes when it opens
    pressed.focus()
    pressed.click()
    await flushPromises()
    expect(document.activeElement).toBe(dialog())
    key('Escape')
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(answer.mock.calls).toEqual([[CLAUDE, false]])
    wrapper.unmount()
  })

  it('goes back to the question when the answer could not be saved too', async () => {
    const { wrapper, press } = open(vi.fn(async () => false))
    await flushPromises()
    document.querySelector<HTMLElement>('[data-testid="pane-default-ask-keep"]')!.focus()
    await press('keep')
    expect(document.activeElement).toBe(dialog())
    wrapper.unmount()
  })

  it('gives both answers the same weight', () => {
    const { wrapper } = open(undefined, [CLAUDE, OTHER])
    const looks = [...document.querySelectorAll('.actions button')].map((b) => b.className)
    expect(looks).toEqual(Array(4).fill('nv-btn'))
    wrapper.unmount()
  })
})

describe('where App shows it', () => {
  // App is not mounted in tests: read from its source, as the other App.*.test.ts do.
  const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
  const shown = app.slice(app.indexOf('const paneDefaultAsksShown ='), app.indexOf('function answerPaneDefaultAsk('))

  it('waits for setup, the release notes and the tour, and stays out of a split-off window', () => {
    for (const part of ['isDetachedWindow', 'onboardingComplete.value !== true', 'whatsNewEntry.value', 'activeTourSteps.value', 'paneDefaultAsksClosed.value']) {
      expect(shown).toContain(part)
    }
  })

  it('stores the answer as the choice for new panes', () => {
    const body = app.slice(app.indexOf('function answerPaneDefaultAsk('))
    expect(body.slice(0, body.indexOf('\n}'))).toContain('setPaneDefault(ask.agentKey, keep ? ask.profileId : null)')
  })
})
