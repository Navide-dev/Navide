// @vitest-environment happy-dom
// One conversation: while the CLI works and no live step shows it, the
// transcript ends in a progress card with the screen's latest lines.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import RichOutputView from '../RichOutputView.vue'
import { paneInputKey, type PaneInputBridge } from '../../composables/usePaneInputBridge'
import type { RichTurn } from '../../lib/richTurns'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

const SCREEN = ['╭──────────╮', '│ > fix it │', '╰──────────╯', '', '✻ Reading src/app.ts', '  esc to interrupt'].join('\n')

function view(status: string, turns: RichTurn[]) {
  const displayStatus = ref(status)
  const b = {
    paneId: 'p1', agentKey: ref('antigravity'), displayStatus,
    typeKeys: vi.fn(), answerKeys: vi.fn(), typeNewline: vi.fn(), insertText: vi.fn(() => true), interrupt: vi.fn(async () => true), stop: vi.fn(),
    draftText: () => '', readScreenTail: () => SCREEN, readVisibleScreen: () => SCREEN, readStyledScreen: () => SCREEN.split('\n').map((t) => ({ sig: t, runs: t ? [{ text: t, style: '' }] : [] })),
    onScreenChange: () => () => {}, cursorKeysApplication: () => false, fontSize: ref(13),
    saveClipboardImage: vi.fn(async () => null), drop: vi.fn(async () => {}), contextMenu: vi.fn(), openPath: vi.fn(), focusTerminal: vi.fn(),
  } satisfies PaneInputBridge
  wrapper = mount(RichOutputView, {
    props: { turns },
    global: { plugins: [i18n], provide: { [paneInputKey as symbol]: b } },
    attachTo: document.body,
  })
  return { w: wrapper, displayStatus }
}

const card = (w: VueWrapper) => w.find('[data-testid="rich-progress"]')

describe('RichOutputView progress card', () => {
  it('closes the transcript under the prompt while the CLI works on a turn with no text yet', async () => {
    const { w } = view('running', [{ id: 1, prompt: 'fix it', reply: '' } as RichTurn])
    await nextTick()
    expect(card(w).exists()).toBe(true)
    const output = w.find('[data-testid="rich-output"]').element
    expect(output.lastElementChild?.getAttribute('data-testid')).toBe('rich-progress')
    // The screen's latest lines, without the input box frame.
    expect(w.find('[data-testid="rich-progress-screen"]').text()).toContain('✻ Reading')
    expect(w.find('[data-testid="rich-progress-screen"]').text()).not.toContain('╭')
  })

  it('stands in for the empty note on a working pane with no turns, and goes once the CLI is idle', async () => {
    const { w, displayStatus } = view('starting', [])
    expect(card(w).exists()).toBe(true)
    expect(w.find('[data-testid="rich-empty"]').exists()).toBe(false)
    displayStatus.value = 'idle'
    await nextTick()
    expect(card(w).exists()).toBe(false)
    expect(w.find('[data-testid="rich-empty"]').exists()).toBe(true)
  })

  it('shows after a finished turn while the next one has not arrived', () => {
    const { w } = view('running', [{ id: 1, prompt: 'a', reply: 'done' } as RichTurn])
    expect(card(w).exists()).toBe(true)
  })

  it('leaves it to the live steps when the latest turn shows them', () => {
    const steps = [{ kind: 'text', text: 'Looking at the file' }] as RichTurn['steps']
    const { w } = view('running', [{ id: 1, prompt: 'a', reply: '', steps } as RichTurn])
    expect(card(w).exists()).toBe(false)
  })

  it('is not there while the CLI asks something: its screen shows under the transcript instead', async () => {
    const { w } = view('awaiting', [{ id: 1, prompt: 'a', reply: '' } as RichTurn])
    await nextTick()
    expect(card(w).exists()).toBe(false)
    expect(w.find('[data-testid="rich-dock"]').text()).toContain('✻ Reading')
  })
})
