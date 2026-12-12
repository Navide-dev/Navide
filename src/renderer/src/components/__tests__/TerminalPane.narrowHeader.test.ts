// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import TerminalPane from '../TerminalPane.vue'
import { createTerminalDockStub } from '../../ports/__tests__/terminalDock.stub'
import { createRichTurns, richTurnsKey } from '../../composables/useRichTurns'
import { channelsKey, useChannels } from '../../composables/useChannels'
import { createMockBackend } from '../../composables/__tests__/mockBackend'

// The CLI header wraps what does not fit onto the next line instead of
// cutting it off. Below a 560px pane it folds exactly five controls (ask
// several, connect a chat channel, reload, rebuild, minimize) into "⋯";
// everything else, ∞ and the input box above all, shows at every width.
// happy-dom does no layout, so this applies the header's container queries
// and the folded pane's rules for each width by hand, and mounts the pane at
// each width to check the "⋯" and what its items do.

const exec = vi.hoisted(() => vi.fn())
vi.mock('@navide/plugin-ui/shared', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@navide/plugin-ui/shared')>()),
  executeCommand: exec,
}))

vi.mock('@navide/terminal', async (importOriginal) => {
  const { ref } = await import('vue')
  const actual = await importOriginal<typeof import('@navide/terminal')>()
  return {
    ...actual,
    useTerminal: () => ({
      mount: vi.fn(), clear: vi.fn(), fit: vi.fn(), typeKeys: vi.fn(), typeNewline: vi.fn(), insertText: vi.fn(() => true),
      interrupt: vi.fn(async () => true), draftText: vi.fn(() => ''), readScreenTail: vi.fn(() => ''),
      readVisibleScreen: vi.fn(() => ''), readVisibleLines: vi.fn(() => []), readStyledScreenRows: vi.fn(() => []),
      onScreenChange: vi.fn(() => () => {}), cursorKeysApplication: vi.fn(() => false), focus: vi.fn(),
      readBufferLines: vi.fn(() => []), viewport: vi.fn(() => ({ top: 0, atBottom: true })),
      scrollToRow: vi.fn(), scrollToBottom: vi.fn(), stopIneffective: { value: false }, pasteText: vi.fn(),
      updateXtermTheme: vi.fn(), setDisableStdin: vi.fn(), displayStatus: ref('running'), sessionId: { value: '' },
      isAltBuffer: ref(false),
    }),
  }
})

const pane = readFileSync(join(__dirname, '../TerminalPane.vue'), 'utf8')
const badge = readFileSync(join(__dirname, '../UsageBadge.vue'), 'utf8')
const styleOf = (src: string): string => src.slice(src.indexOf('<style'))

// The header's container is the pane minus its 1px borders and the header's
// 12px + 52px side padding.
const containerWidth = (paneWidth: number): number => paneWidth - 2 - 12 - 52

interface Rule { selector: string; body: string }

/** Top-level rules plus the rules of every `cli-pane-header` query that
 *  matches a header `width` wide, in source order. */
function rulesAt(style: string, width: number): Rule[] {
  const rules: Rule[] = []
  let i = style.indexOf('>') + 1
  const end = style.lastIndexOf('</style>')
  const take = (from: number, to: number): void => {
    const re = /([^{}]+)\{([^{}]*)\}/g
    const chunk = style.slice(from, to)
    for (const m of chunk.matchAll(re)) {
      const selector = m[1].replace(/\/\*[\s\S]*?\*\//g, '').trim()
      if (selector) rules.push({ selector, body: m[2] })
    }
  }
  while (i < end) {
    const at = style.indexOf('@container', i)
    if (at < 0 || at > end) { take(i, end); break }
    take(i, at)
    const open = style.indexOf('{', at)
    let depth = 1
    let j = open + 1
    while (depth > 0) {
      if (style[j] === '{') depth++
      else if (style[j] === '}') depth--
      j++
    }
    const head = style.slice(at, open)
    const max = /cli-pane-header \(max-width: (\d+)px\)/.exec(head)
    if (max && width <= Number(max[1])) take(open + 1, j - 1)
    i = j
  }
  return rules
}

function decl(rules: Rule[], selector: string, prop: string): string | undefined {
  let value: string | undefined
  for (const r of rules) {
    if (!r.selector.split(',').map((s) => s.trim()).includes(selector)) continue
    for (const m of r.body.matchAll(new RegExp(`(?:^|[;\\s])${prop}:\\s*([^;]+);`, 'g'))) value = m[1].trim()
  }
  return value
}

const ROW = '.pane:not(.pane-agent) .header-main'
const CONTROLS = ['.role-chip', ':deep(.ps-anchor)', '.multi-answer-btn', '.rich-toggle', '.readback-toggle', '.muted-inline']

/** The fold width, read from the component so the two cannot drift. */
const FOLD_BELOW = Number(/const HEADER_FOLD_BELOW_PX = (\d+)/.exec(pane)?.[1])
/** What a folded pane hides: the selectors of its display:none rules. */
const foldedHides = (style: string): string[] => rulesAt(style, Infinity)
  .filter((r) => r.selector.includes('.pane.pane-folded') && /display:\s*none/.test(r.body))
  .flatMap((r) => r.selector.split(',').map((s) => s.trim()))
const FOLDED = [
  '.pane.pane-folded .multi-answer-btn',
  '.pane.pane-folded .header-main :deep(.pch-btn)',
  '.pane.pane-folded :deep(.rich-reload)',
  '.pane.pane-folded .rebuild-btn',
  '.pane.pane-folded .minimize-btn',
]
/** Shown at every width: ∞ (Prompt skills), role, status, the view toggle, the input box. */
const ALWAYS = ['.loop-btn', 'ps-anchor', '.role-chip', '.status', '.rich-toggle', 'rich-composer', 'composer-meta', 'header-more']

describe.each([218, 428, 860, 1280])('TerminalPane – CLI header in a %ipx pane', (paneWidth) => {
  const width = containerWidth(paneWidth)
  const rules = rulesAt(styleOf(pane), width)
  const badgeRules = rulesAt(styleOf(badge), width)

  it('wraps the row instead of clipping it', () => {
    expect(decl(rules, ROW, 'flex-wrap')).toBe('wrap')
    expect(decl(rules, ROW, 'overflow')).toBeUndefined()
    expect(decl(rules, ROW, 'height')).toBeUndefined()
  })

  it('keeps every control in place', () => {
    for (const c of CONTROLS) expect(decl(rules, `${ROW} > ${c}`, 'display')).toBeUndefined()
  })

  // The account badge keeps its own width steps: the name shrinks to its
  // first character, then the trailing note goes, then the name; the figure
  // always shows.
  it('keeps the account figure, folding the badge by its own width steps', () => {
    const hides = rules.filter((r) => /usage-badge/.test(r.selector) && /display:\s*none/.test(r.body))
    expect(hides).toEqual([])
    expect(decl(badgeRules, '.usage-badge-num', 'display')).not.toBe('none')
    expect(decl(badgeRules, '.usage-badge-name-text', 'display')).toBe(width <= 360 ? 'none' : undefined)
    expect(decl(badgeRules, '.usage-badge small', 'display')).toBe(width <= 300 ? 'none' : undefined)
    expect(decl(badgeRules, '.usage-badge-name', 'display') === 'none').toBe(width <= 200)
  })
})

describe('TerminalPane – CLI header layout', () => {
  it('has no width-dependent rule for the CLI row', () => {
    const queries = [...styleOf(pane).matchAll(/@container cli-pane-header[^{]*\{/g)].map((m) => m.index ?? 0)
    for (const at of queries) {
      const body = styleOf(pane).slice(at, styleOf(pane).indexOf('\n}', at))
      expect(body).not.toContain('.pane:not(.pane-agent) .header-main')
    }
  })

  it('ends a line-long notice in an ellipsis rather than overflowing', () => {
    const rules = rulesAt(styleOf(pane), containerWidth(218))
    expect(decl(rules, `${ROW} > *`, 'max-width')).toBe('100%')
    expect(decl(rules, `${ROW} > .stuck-inline`, 'text-overflow')).toBe('ellipsis')
  })
})

describe('TerminalPane – the narrow CLI header folds five controls into ⋯', () => {
  let wrapper: VueWrapper | undefined
  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    exec.mockReset()
  })

  function mountAt(paneWidth: number, props: Record<string, unknown> = {}): VueWrapper {
    const width = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(function (this: HTMLElement) {
      return this.classList.contains('pane') ? paneWidth : 0
    })
    const backend = createMockBackend('connected').backend
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    wrapper = mount(TerminalPane as any, {
      props: {
        paneId: 'pane-1', title: 'Claude', agentKey: 'claude', terminalPort: createTerminalDockStub(), cliProfiles: {},
        askSeveral: vi.fn(), rebuildVisible: true, canRebuild: true, setRole: vi.fn(), ...props,
      },
      global: {
        plugins: [i18n],
        provide: {
          [richTurnsKey as symbol]: createRichTurns({ on: (() => {}) as never }, { accepts: () => true }),
          [channelsKey as symbol]: useChannels(backend),
        },
      },
      attachTo: document.body,
    })
    width.mockRestore()
    return wrapper
  }

  it('folds below 560px, where the full row stops fitting', () => {
    expect(FOLD_BELOW).toBe(560)
  })

  it('hides exactly ask several, the channel button, reload, rebuild and minimize when folded', () => {
    expect(foldedHides(styleOf(pane)).sort()).toEqual([...FOLDED].sort())
    for (const sel of foldedHides(styleOf(pane))) {
      for (const kept of ALWAYS) expect(sel).not.toContain(kept)
    }
  })

  it.each([1280, 860, 640])('lays all five out and shows no ⋯ in a %ipx pane', async (w) => {
    const pane = mountAt(w)
    await flushPromises()
    expect(pane.get('.pane').classes()).not.toContain('pane-folded')
    expect(pane.find('[data-testid="header-more"]').exists()).toBe(false)
    expect(pane.find('[data-testid="pane-multi-answer"]').exists()).toBe(true)
    expect(pane.find('.rebuild-btn').exists()).toBe(true)
    expect(pane.find('.minimize-btn').exists()).toBe(true)
    expect(pane.find('[data-testid="channel-connect"]').exists()).toBe(true)
  })

  it.each([540, 428, 218])('folds the five into ⋯ in a %ipx pane, keeping ∞, role, status and the view toggle', async (w) => {
    const pane = mountAt(w)
    await flushPromises()
    expect(pane.get('.pane').classes()).toContain('pane-folded')
    expect(pane.find('[data-testid="header-more"]').exists()).toBe(true)
    for (const sel of ['.loop-btn', '[data-testid="role-chip"]', '.status', '[data-testid="rich-toggle"]']) {
      expect(pane.find(sel).exists()).toBe(true)
    }
    await pane.get('[data-testid="header-more"]').trigger('click')
    const items = [...document.querySelectorAll<HTMLElement>('[data-testid="header-more-menu"] [role="menuitem"]')]
    expect(items.map((el) => el.dataset.testid)).toEqual([
      'more-menu-ask-several', 'more-menu-channel', 'more-menu-rebuild', 'more-menu-minimize',
    ])
  })

  it('offers reload in ⋯ only while the Formatted view shows, and the input box stays', async () => {
    const pane = mountAt(428)
    await flushPromises()
    await pane.get('[data-testid="rich-toggle-rich"]').trigger('click')
    await flushPromises()
    expect(pane.find('[data-testid="rich-composer-input"]').exists()).toBe(true)
    await pane.get('[data-testid="header-more"]').trigger('click')
    expect(document.querySelector('[data-testid="more-menu-reload"]')).not.toBeNull()
  })

  it('runs what each folded button runs', async () => {
    const askSeveral = vi.fn()
    const pane = mountAt(428, { askSeveral })
    await flushPromises()
    const pick = async (id: string): Promise<void> => {
      await pane.get('[data-testid="header-more"]').trigger('click')
      document.querySelector<HTMLElement>(`[data-testid="${id}"]`)!.click()
      await flushPromises()
    }
    await pick('more-menu-ask-several')
    expect(askSeveral).toHaveBeenCalledTimes(1)
    await pick('more-menu-rebuild')
    expect(pane.emitted('rebuild')).toHaveLength(1)
    await pick('more-menu-minimize')
    expect(pane.emitted('minimize')).toHaveLength(1)
    // No chat app set up yet: the connect button sends the person to Settings.
    await pick('more-menu-channel')
    expect(exec).toHaveBeenCalledWith('workbench.action.openSettingsChannels')
    expect(document.querySelector('[data-testid="header-more-menu"]')).toBeNull()
  })

  it('opens and walks the menu from the keyboard, and Esc closes it', async () => {
    const pane = mountAt(428)
    await flushPromises()
    await pane.get('[data-testid="header-more"]').trigger('click')
    await flushPromises()
    const menu = document.querySelector<HTMLElement>('[data-testid="header-more-menu"]')!
    const items = [...menu.querySelectorAll<HTMLElement>('[role="menuitem"]')]
    expect(document.activeElement).toBe(items[0])
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(document.activeElement).toBe(items[1])
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }))
    expect(document.activeElement).toBe(items[items.length - 1])
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(document.querySelector('[data-testid="header-more-menu"]')).toBeNull()
  })
})
