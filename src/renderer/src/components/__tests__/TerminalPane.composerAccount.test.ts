// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import TerminalPane from '../TerminalPane.vue'
import UsageBadge from '../UsageBadge.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'
import { createRichTurns, richTurnsKey } from '../../composables/useRichTurns'
import { paneSendKey } from '../../composables/usePaneSend'

// The Formatted view repeats the title bar's account badge as the first item
// of the row under its input box, wired as the title bar's is.

vi.mock('@navide/terminal', async (importOriginal) => {
  const { ref } = await import('vue')
  const actual = await importOriginal<typeof import('@navide/terminal')>()
  return {
    ...actual,
    useTerminal: () => ({
      mount: vi.fn(), fit: vi.fn(), typeKeys: vi.fn(), draftText: vi.fn(() => ''), readScreenTail: vi.fn(() => ''),
      readVisibleScreen: vi.fn(() => ''), readVisibleLines: vi.fn(() => []), readStyledScreenRows: vi.fn(() => []),
      onScreenChange: vi.fn(() => () => {}), cursorKeysApplication: vi.fn(() => false), focus: vi.fn(),
      readBufferLines: vi.fn(() => []), viewport: vi.fn(() => ({ top: 0, atBottom: true })),
      scrollToRow: vi.fn(), scrollToBottom: vi.fn(), stopIneffective: { value: false }, pasteText: vi.fn(),
      updateXtermTheme: vi.fn(), setDisableStdin: vi.fn(), displayStatus: ref('running'), sessionId: { value: '' },
      isAltBuffer: ref(false),
    }),
  }
})

const OPTIONS = {
  agent_key: 'claude', model: 'opus', effort: '', supports_model: true, efforts: [],
  models: [{ id: 'opus', label: 'Opus' }], listed: true,
}

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

async function formatted(props: Record<string, unknown> = {}): Promise<VueWrapper> {
  const send = vi.fn(async (type: string) => ({
    id: '1', type, ok: true, error: null, timestamp: '',
    payload: type === 'pane.model_options' ? OPTIONS : { ok: true },
  }))
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  wrapper = mount(TerminalPane as any, {
    props: {
      paneId: 'pane-1', title: 'Claude', agentKey: 'claude', profileId: 'acct-1', accountFollow: 'follow',
      terminalPort: createTerminalDockStub(), cliProfiles: {}, switchCli: vi.fn(), ...props,
    },
    global: {
      plugins: [i18n],
      stubs: { teleport: true, UsageBadge: true, ApiKeyPaneChip: true },
      provide: { [richTurnsKey as symbol]: createRichTurns({ on: (() => {}) as never }, { accepts: () => true }), [paneSendKey as symbol]: send },
    },
    attachTo: document.body,
  }) as VueWrapper
  await wrapper.get('[data-testid="rich-toggle-rich"]').trigger('click')
  await flushPromises()
  return wrapper
}

const badges = (w: VueWrapper) => w.findAllComponents(UsageBadge)

describe('TerminalPane – account badge under the Formatted input', () => {
  it('comes first, before the model, Switch CLI and Stop', async () => {
    const w = await formatted()
    const row = [...w.get('.rich-meta').element.children]
    expect(row.map((e) => e.getAttribute('data-testid') ?? e.tagName.toLowerCase())).toEqual([
      'usage-badge-stub', 'rich-model', 'rich-switch-cli', 'rich-interrupt-stop', 'rich-send',
    ])
  })

  it('reads the same account as the title bar badge and forwards its follow toggle', async () => {
    const w = await formatted()
    const [header, row] = badges(w)
    expect(badges(w)).toHaveLength(2)
    expect(row.props()).toEqual(header.props())
    // The welcome tour points at the title bar's badge only.
    expect(w.findAll('[data-tour="usage-badge"]')).toHaveLength(1)
    row.vm.$emit('toggle-pane-follow')
    expect(w.emitted('toggle-account-follow')).toHaveLength(1)
  })

  // Started on, or taken by, an API key: neither badge may name another account.
  it.each([
    ['follows the account', { profileId: undefined, accountId: 'key', accountFollow: 'follow' }],
    ['is fixed to the key', { profileId: 'key', accountId: 'key', accountFollow: 'fixed' }],
  ])('names the account the CLI runs on in both places when the pane %s', async (_how, props) => {
    const [header, row] = badges(await formatted(props))
    expect(header.props('paneAccountId')).toBe('key')
    expect(row.props()).toEqual(header.props())
  })

  it('is absent in the terminal view', async () => {
    const w = await formatted()
    await w.get('[data-testid="rich-toggle-terminal"]').trigger('click')
    expect(badges(w)).toHaveLength(1)
  })

  it('is absent where the title bar shows no account badge either', async () => {
    const w = await formatted({ sshRemote: { host: 'example', cli: 'claude' } })
    expect(w.find('.rich-meta').exists()).toBe(true)
    expect(badges(w)).toHaveLength(0)
  })
})
