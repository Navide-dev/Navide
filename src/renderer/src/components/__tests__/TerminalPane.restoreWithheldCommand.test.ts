// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'

// For the one test below that mounts the pane: no terminal, no backend.
vi.mock('@navide/terminal', async (importOriginal) => {
  const { ref } = await import('vue')
  return {
    ...(await importOriginal<typeof import('@navide/terminal')>()),
    useTerminal: () => ({
      mount: vi.fn(),
      stopIneffective: { value: false },
      pasteText: vi.fn(),
      updateXtermTheme: vi.fn(),
      setDisableStdin: vi.fn(),
      displayStatus: ref('idle'),
      sessionId: { value: '' },
      isAltBuffer: ref(false),
    }),
  }
})

// Source guard for the "stored command was not run" notice. Mounting TerminalPane
// starts the terminal/backend lifecycle, so — like the other App/pane guards — we
// assert against the component source: the notice must be a plain pane-level
// banner driven ONLY by the withheld command, so every pane kind (plain terminal
// and every CLI vendor, agent or not) shows it the same way. If it were gated by
// the pane's surface (agentView / richMode) or a transport (remote / ssh), a pane
// that does not take that surface would silently drop the notice — a stored
// command withheld with nothing shown.
const SRC = readFileSync(
  resolve(__dirname, '..', 'TerminalPane.vue'),
  'utf8',
)

describe('TerminalPane withheld-command notice', () => {
  it('renders the notice banner, gated only by showWithheldCommand', () => {
    expect(SRC).toContain('v-if="showWithheldCommand"')
    expect(SRC).toContain('class="withheld-command"')
    expect(SRC).toContain('data-testid="restore-withheld-command"')
  })

  it('drives the banner off the withheld command alone, not the pane surface', () => {
    const m = SRC.match(/const showWithheldCommand = computed<boolean>\(\(\) =>([^\n]*)\)/)
    expect(m).not.toBeNull()
    const body = m![1]
    expect(body).toContain('props.restoreWithheldCommand')
    // Not tied to any surface or transport — those would hide it on some panes.
    for (const gate of ['agentView', 'richMode', 'richSupported', 'props.remote', 'sshRemote']) {
      expect(body).not.toContain(gate)
    }
  })

  it('shows the command through the display formatter, never raw', () => {
    expect(SRC).toContain('formatWithheldCommandForDisplay(props.restoreWithheldCommand)')
    expect(SRC).toContain('{{ withheldCommandDisplay }}')
  })

  it('copies the original command, not the escaped display rendering', () => {
    const m = SRC.match(/async function copyWithheldCommand\(\): Promise<void> \{([\s\S]*?)\n\}/)
    expect(m).not.toBeNull()
    const body = m![1]
    expect(body).toContain('navigator.clipboard.writeText(command)')
    expect(body).toContain('const command = props.restoreWithheldCommand')
    // The copy must be the stored line, so it must NOT run the display transform.
    expect(body).not.toContain('formatWithheldCommandForDisplay')
  })

  it('offers copy and dismiss; dismiss is a callback prop (not an emit, to keep the on* props stable)', () => {
    expect(SRC).toContain('data-testid="restore-withheld-copy"')
    expect(SRC).toContain('data-testid="restore-withheld-dismiss"')
    expect(SRC).toContain('restoreWithheldDismiss?.()')
    // Must NOT reintroduce an emit for dismiss — that regressed onScreen typing.
    expect(SRC).not.toContain("'dismiss-withheld-command'")
  })

  it('offers a retry button only when the check was unreachable, disabled while a retry is in flight', () => {
    expect(SRC).toContain('data-testid="restore-withheld-retry"')
    expect(SRC).toContain('v-if="restoreWithheldRetryable"')
    expect(SRC).toContain(':disabled="restoreWithheldRetrying"')
    expect(SRC).toContain('restoreWithheldRetry?.()')
  })

  it('shows the retryable note while retryable, the plain foreign-command note otherwise', () => {
    const m = SRC.match(/const withheldNoteKey = computed<string>\(\(\) =>([\s\S]*?)\n\)/)
    expect(m).not.toBeNull()
    expect(m![1]).toContain(
      "props.restoreWithheldRetryable ? 'pane.restoreWithheld.note-retry' : 'pane.restoreWithheld.note'"
    )
    expect(SRC).toContain('{{ $t(withheldNoteKey) }}')
  })

  it('warns on copy when the original command carries hidden/control characters', () => {
    const m = SRC.match(/async function copyWithheldCommand\(\): Promise<void> \{([\s\S]*?)\n\}/)
    expect(m).not.toBeNull()
    const body = m![1]
    expect(body).toContain('commandHasHiddenCharacters(command)')
    expect(body).toContain('pane.restoreWithheld.copied-warning')
  })

  // The grid's layout bar floats over the bottom-right corner of the stage and
  // sits above the pane's own notices, so this one has to clear it: its buttons
  // are right-aligned on the bottom row.
  it('clears the layout bar floating over the bottom-right pane', () => {
    const app = readFileSync(resolve(__dirname, '..', '..', 'App.vue'), 'utf8')
    const px = (css: string, rule: string, prop: string): number => {
      const block = css.split(`\n${rule} {`)[1]?.split('\n}')[0] ?? ''
      return Number(block.match(new RegExp(`\\n\\s*${prop}: (\\d+)px`))?.[1])
    }
    const barTop = px(app, '.grid-layout-bar', 'bottom')
      + px(app, '.grid-page-btn', 'height')
      + 2 * px(app, '.grid-layout-bar', 'padding')
      + 2 // its border
    expect(barTop).toBeGreaterThan(0)
    expect(px(SRC, '.withheld-command', 'bottom')).toBeGreaterThan(barTop)
  })
})

describe('TerminalPane withheld-command copy', () => {
  afterEach(() => vi.restoreAllMocks())

  it('copies all of a command longer than the box that shows it', async () => {
    const options = Array.from({ length: 200 }, (_, i) => `--made-up-option-${i + 1} value-${i + 1}`)
    const command = `claude ${options.join(' ')}`
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const wrapper = mount(TerminalPane as any, {
      props: {
        paneId: 'pane-1', title: 'Claude', terminalPort: createTerminalDockStub(), cliProfiles: {},
        restoreWithheldCommand: command,
      },
      global: { mocks: { $t: (key: string) => key } },
    })
    expect(wrapper.get('[data-testid="restore-withheld-command-text"]').text()).toBe(command)
    await wrapper.get('[data-testid="restore-withheld-copy"]').trigger('click')
    expect(writeText.mock.calls).toEqual([[command]])
    wrapper.unmount()
  })
})
