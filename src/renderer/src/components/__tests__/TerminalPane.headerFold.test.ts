// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { mount, type VueWrapper } from '@vue/test-utils'
import type { Ref } from 'vue'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'

// The CLI header keeps its controls in the row at every width, in the place
// they have always had; a narrow header shrinks its badges instead of folding
// the controls behind "…". Container queries do the shrinking (no layout in
// happy-dom), so this covers the template and pins the CSS.
// Same harness as TerminalPane.muteBadge.test.ts.

const mockTerminal = vi.hoisted(() => ({ displayStatus: null as unknown as Ref<string> }))

vi.mock('@navide/terminal', async (importOriginal) => {
  const { ref } = await import('vue')
  const actual = await importOriginal<typeof import('@navide/terminal')>()
  mockTerminal.displayStatus = ref('idle')
  return {
    ...actual,
    useTerminal: () => ({
      mount: vi.fn(),
      stopIneffective: { value: false },
      pasteText: vi.fn(),
      updateXtermTheme: vi.fn(),
      setDisableStdin: vi.fn(),
      displayStatus: mockTerminal.displayStatus,
      sessionId: { value: '' },
      isAltBuffer: ref(false)
    })
  }
})

function mountPane(props: Record<string, unknown>): VueWrapper {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  return mount(TerminalPane as any, {
    attachTo: document.body,
    props: {
      paneId: 'pane-1',
      title: 'Claude',
      terminalPort: createTerminalDockStub(),
      cliProfiles: {},
      ...props,
    },
    global: { mocks: { $t: (key: string) => key } }
  })
}

const style = readFileSync(join(__dirname, '../TerminalPane.vue'), 'utf8').split('<style')[1]

describe('TerminalPane – CLI header controls', () => {
  let wrapper: VueWrapper

  afterEach(() => {
    wrapper.unmount()
    document.body.innerHTML = ''
  })

  it('shows every control in the header row, in its usual order, with no "…"', () => {
    wrapper = mountPane({ agentKey: 'claude', muted: true, readbackAvailable: true, askSeveral: () => {}, setRole: () => {} })
    const row = wrapper.get('.header-main').element
    const order = ['.role-chip', '.ps-anchor', '.muted-inline', '.multi-answer-btn', '.readback-toggle', '.rich-toggle']
    const at = order.map((sel) => [...row.children].findIndex((el) => el.matches(sel)))
    expect(at.every((i) => i >= 0), `missing: ${order.filter((_, i) => at[i] < 0).join(', ')}`).toBe(true)
    expect([...at].sort((x, y) => x - y)).toEqual(at)
    expect(wrapper.find('[data-testid="header-more-badges"]').exists()).toBe(false)
    expect(document.querySelector('[data-testid="header-more-menu"]')).toBeNull()
  })

  it('never hides a control at a narrow width', () => {
    const queries = style.split('@container cli-pane-header').slice(1).map((q) => q.slice(0, q.indexOf('\n}\n')))
    for (const q of queries) {
      const width = Number(/max-width: (\d+)px/.exec(q)?.[1])
      if (width <= 140) continue  // the tiniest header wraps instead; pinned in titleWidth
      expect(q, `${width}px hides a control`).not.toMatch(/(role-chip|ps-anchor|multi-answer-btn|rich-toggle|readback-toggle|muted-inline)[^{}]*\{[^}]*display: none/)
    }
  })

  it('lets the badges give way before the controls', () => {
    expect(style).toMatch(/\.header-main :deep\(\.ps-anchor\),[^{]*\.multi-answer-btn,[^{]*\.readback-toggle,[^{]*\.muted-inline \{ flex: none; \}/)
    expect(style).toMatch(/\.header-main > \.status \{ flex-shrink: 1; min-width: 3em;/)
  })
})
