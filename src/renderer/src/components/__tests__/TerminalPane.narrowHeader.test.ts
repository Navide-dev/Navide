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
// cutting it off, and folds nothing at any width: its "⋯" (role, ask several,
// notification mute) is there at every width, and only the Formatted view's
// reload joins it below a 560px pane. happy-dom does no layout, so this
// applies the header's container queries and the folded pane's rules for each
// width by hand, and mounts the pane at each width to check the "⋯" and what
// its items do.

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
const rich = readFileSync(join(__dirname, '../RichOutputView.vue'), 'utf8')
const styleOf = (src: string): string => src.slice(src.indexOf('<style'))

// The header's container is the pane minus its 1px borders and the CLI
// header's 16px side padding.
const containerWidth = (paneWidth: number): number => paneWidth - 2 - 16 - 16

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
const HINTS = '.pane:not(.pane-agent) .header-hints'
const CONTROLS = [
  `${ROW} > :deep(.ps-anchor)`, `${ROW} > .readback-toggle`, `${ROW} > .header-actions`,
  '.pane:not(.pane-agent) .header-actions > .rich-toggle', '.pane:not(.pane-agent) .header-actions > .rebuild-btn',
  '.pane:not(.pane-agent) .header-actions > .minimize-btn', '.pane:not(.pane-agent) .header-actions > .header-more',
  `${HINTS} > .muted-inline`, `${HINTS} > .commander-chip`, `${HINTS} > .commander-state-chip`,
]

/** The fold width, read from the component so the two cannot drift. */
const FOLD_BELOW = Number(/const HEADER_FOLD_BELOW_PX = (\d+)/.exec(pane)?.[1])
/** What a folded pane hides: the selectors of its display:none rules. */
const foldedHides = (style: string): string[] => rulesAt(style, Infinity)
  .filter((r) => r.selector.includes('.pane.pane-folded') && /display:\s*none/.test(r.body))
  .flatMap((r) => r.selector.split(',').map((s) => s.trim()))
const FOLDED = ['.pane.pane-folded :deep(.rich-reload)']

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
    for (const c of CONTROLS) expect(decl(rules, c, 'display')).toBeUndefined()
  })

  // A CLI pane's commander chips sit in a hint row that wraps, so no width
  // drops them; only an agent pane's header still does.
  it('drops no commander chip from a CLI pane', () => {
    for (const c of ['.commander-chip', '.commander-state-chip']) expect(decl(rules, c, 'display')).toBeUndefined()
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

  // On an API key there is no figure: the initial is all that is left.
  it('never leaves the badge of a pane on an API key empty', () => {
    if (width <= 200) expect(decl(badgeRules, '.usage-badge-name.on-key', 'display')).toBe('inline-flex')
    const row = rulesAt(styleOf(rich), 230)
    expect(decl(row, '.rich-meta :deep(.usage-badge-name)', 'display')).toBeUndefined()
    expect(decl(row, '.rich-meta :deep(.usage-badge-name:not(.on-key))', 'display')).toBe('none')
  })
})

describe('TerminalPane – CLI header layout', () => {
  it('has no width-dependent rule for the CLI row or its hint row', () => {
    const queries = [...styleOf(pane).matchAll(/@container cli-pane-header[^{]*\{/g)].map((m) => m.index ?? 0)
    for (const at of queries) {
      const body = styleOf(pane).slice(at, styleOf(pane).indexOf('\n}', at))
      expect(body).not.toContain('.pane:not(.pane-agent) .header-main')
      expect(body).not.toContain('.pane:not(.pane-agent) .header-hints')
    }
  })

  it('ends a line-long notice in an ellipsis rather than overflowing', () => {
    const rules = rulesAt(styleOf(pane), containerWidth(218))
    expect(decl(rules, `${ROW} > *`, 'max-width')).toBe('100%')
    expect(decl(rules, `${HINTS} > *`, 'max-width')).toBe('100%')
    expect(decl(rules, `${HINTS} > .stuck-inline`, 'text-overflow')).toBe('ellipsis')
  })

  it('puts the hint row on a line of its own under the first row, and the buttons at its right end', () => {
    const rules = rulesAt(styleOf(pane), Infinity)
    expect(decl(rules, HINTS, 'flex-basis')).toBe('100%')
    expect(decl(rules, HINTS, 'order')).toBe('1')
    expect(decl(rules, HINTS, 'flex-wrap')).toBe('wrap')
    expect(decl(rules, '.pane:not(.pane-agent) .header-actions', 'margin-left')).toBe('auto')
  })

  it('leaves the agent header as it was: both groups lay out inline there', () => {
    const rules = rulesAt(styleOf(pane), Infinity)
    expect(decl(rules, '.pane.pane-agent .header-hints', 'display')).toBe('contents')
    expect(decl(rules, '.pane.pane-agent .header-actions', 'display')).toBe('contents')
  })
})

describe('TerminalPane – the CLI header ⋯ at every width', () => {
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

  const items = (): HTMLElement[] =>
    [...document.querySelectorAll<HTMLElement>('[data-testid="header-more-menu"] [role^="menuitem"]')]

  it('moves reload into ⋯ below 560px', () => {
    expect(FOLD_BELOW).toBe(560)
  })

  it('hides only the Formatted view reload in a narrow pane', () => {
    expect(foldedHides(styleOf(pane)).sort()).toEqual([...FOLDED].sort())
  })

  it.each([1280, 860, 640, 540, 428, 218])('keeps every control in the header and shows ⋯ in a %ipx pane', async (w) => {
    const pane = mountAt(w)
    await flushPromises()
    expect(pane.get('.pane').classes().includes('pane-folded')).toBe(w < FOLD_BELOW)
    const actions = pane.get('.header-actions')
    expect(actions.find('[data-testid="header-more"]').exists()).toBe(true)
    expect(actions.find('.rebuild-btn').exists()).toBe(true)
    expect(actions.find('.minimize-btn').exists()).toBe(true)
    expect(actions.find('[data-testid="channel-connect"]').exists()).toBe(true)
    expect(actions.find('[data-testid="rich-toggle"]').exists()).toBe(true)
    // Rebuild and minimize sit in the header row now, not in the pane's corner.
    expect(pane.findAll('.rebuild-btn')).toHaveLength(1)
    expect(pane.findAll('.minimize-btn')).toHaveLength(1)
    for (const sel of ['.loop-btn', '.status']) {
      expect(pane.find(sel).exists()).toBe(true)
    }
    // Ask several and role live in ⋯ only.
    expect(pane.find('[data-testid="pane-multi-answer"]').exists()).toBe(false)
    expect(pane.find('[data-testid="role-chip"]').exists()).toBe(false)
    await pane.get('[data-testid="header-more"]').trigger('click')
    expect(items().map((el) => el.dataset.testid)).toEqual([
      'more-menu-role', 'more-menu-ask-several', 'more-menu-mute',
    ])
  })

  it('offers reload in ⋯ only in a narrow pane while the Formatted view shows, and the input box stays', async () => {
    const narrow = mountAt(428)
    await flushPromises()
    await narrow.get('[data-testid="rich-toggle-rich"]').trigger('click')
    await flushPromises()
    expect(narrow.find('[data-testid="rich-composer-input"]').exists()).toBe(true)
    await narrow.get('[data-testid="header-more"]').trigger('click')
    expect(items().map((el) => el.dataset.testid)).toEqual([
      'more-menu-role', 'more-menu-ask-several', 'more-menu-reload', 'more-menu-mute',
    ])
    narrow.unmount()
    const wide = mountAt(860)
    await flushPromises()
    await wide.get('[data-testid="rich-toggle-rich"]').trigger('click')
    await flushPromises()
    await wide.get('[data-testid="header-more"]').trigger('click')
    expect(document.querySelector('[data-testid="more-menu-reload"]')).toBeNull()
  })

  it('leaves ask several out of ⋯ when the window offers none, as the header button did', async () => {
    const pane = mountAt(860, { askSeveral: undefined })
    await flushPromises()
    await pane.get('[data-testid="header-more"]').trigger('click')
    expect(document.querySelector('[data-testid="more-menu-ask-several"]')).toBeNull()
  })

  it('runs what each item stands for', async () => {
    const askSeveral = vi.fn()
    const pane = mountAt(860, { askSeveral })
    await flushPromises()
    const pick = async (id: string): Promise<void> => {
      await pane.get('[data-testid="header-more"]').trigger('click')
      document.querySelector<HTMLElement>(`[data-testid="${id}"]`)!.click()
      await flushPromises()
    }
    await pick('more-menu-ask-several')
    expect(askSeveral).toHaveBeenCalledTimes(1)
    expect(document.querySelector('[data-testid="header-more-menu"]')).toBeNull()
    await pick('more-menu-mute')
    expect(pane.emitted('toggle-mute')).toHaveLength(1)
    await pick('more-menu-role')
    expect(document.querySelector('[data-testid="role-menu"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="header-more-menu"]')).toBeNull()
    // Reached from the keyboard too: focus lands on the current role.
    expect(document.activeElement).toBe(document.querySelector('[data-testid="role-menu"] [aria-checked="true"]'))
  })

  it.each([false, true])('shows the mute toggle checked exactly while the pane is muted (%s)', async (muted) => {
    const pane = mountAt(860, { muted })
    await flushPromises()
    await pane.get('[data-testid="header-more"]').trigger('click')
    const item = document.querySelector<HTMLElement>('[data-testid="more-menu-mute"]')!
    expect(item.getAttribute('role')).toBe('menuitemcheckbox')
    expect(item.getAttribute('aria-checked')).toBe(String(muted))
    expect(item.textContent).toContain(i18n.global.t('pane.terminal.more-menu.mute'))
  })

  it('opens and walks the menu from the keyboard, and Esc closes it', async () => {
    const pane = mountAt(428)
    await flushPromises()
    await pane.get('[data-testid="header-more"]').trigger('click')
    await flushPromises()
    const menu = document.querySelector<HTMLElement>('[data-testid="header-more-menu"]')!
    const list = items()
    expect(document.activeElement).toBe(list[0])
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(document.activeElement).toBe(list[1])
    // The mute toggle, a menuitemcheckbox, is walked like the other items.
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }))
    expect(document.activeElement).toBe(list[list.length - 1])
    expect(list[list.length - 1].dataset.testid).toBe('more-menu-mute')
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(document.querySelector('[data-testid="header-more-menu"]')).toBeNull()
    expect(document.activeElement).toBe(pane.get('[data-testid="header-more"]').element)
  })
})

describe('TerminalPane – the CLI header hint row', () => {
  let wrapper: VueWrapper | undefined
  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
  })

  function mountWith(props: Record<string, unknown> = {}): VueWrapper {
    const backend = createMockBackend('connected').backend
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    wrapper = mount(TerminalPane as any, {
      props: { paneId: 'pane-1', title: 'Claude', agentKey: 'claude', terminalPort: createTerminalDockStub(), cliProfiles: {}, ...props },
      global: { plugins: [i18n], provide: { [channelsKey as symbol]: useChannels(backend) } },
      attachTo: document.body,
    })
    return wrapper
  }

  it('is not there while it would be empty', async () => {
    const pane = mountWith()
    await flushPromises()
    expect(pane.find('[data-testid="pane-header-hints"]').exists()).toBe(false)
  })

  it.each([
    ['routing', { routing: { category: 'code', layer: 'global', rank: 1, skipped: [], overridden: [], agent: 'codex' } }, '[data-testid="routing-pane-chip"]'],
    ['commander mark', { isCommander: true }, '.commander-inline'],
    ['queued messages', { queuedMessages: 2 }, '[data-testid="queued-messages"]'],
    ['muted', { muted: true }, '.muted-inline'],
    ['login expired', { loginExpired: true }, '.login-expired-inline'],
    ['tools never connected', { mcpNeverConnected: true }, '.mcp-never-connected-inline'],
    ['stuck', { stuckSince: Date.now() }, '.stuck-inline'],
    ['stale config', { staleConfig: ['mcp'] }, '[data-testid="stale-config-badge"]'],
    ['new version', { updateAvailable: { version: '1.0.0', latest: '1.1.0' } }, '[data-testid="update-available-badge"]'],
    ['quota exhausted', { usageLimitHit: true }, '.usage-limit-inline'],
  ])('shows under the first row with the %s chip in it', async (_name, props, sel) => {
    const pane = mountWith(props)
    await flushPromises()
    const hints = pane.get('[data-testid="pane-header-hints"]')
    expect(hints.find(sel).exists()).toBe(true)
    expect(hints.element.parentElement).toBe(pane.get('.header-main').element)
  })

  it('shows several chips side by side, hiding none', async () => {
    const pane = mountWith({ muted: true, queuedMessages: 1, loginExpired: true, usageLimitHit: true })
    await flushPromises()
    const hints = pane.get('[data-testid="pane-header-hints"]')
    for (const sel of ['.muted-inline', '[data-testid="queued-messages"]', '.login-expired-inline', '.usage-limit-inline']) {
      expect(hints.find(sel).exists()).toBe(true)
    }
  })

  it('keeps the muted badge a way to unmute', async () => {
    const pane = mountWith({ muted: true })
    await flushPromises()
    await pane.get('[data-testid="pane-header-hints"] .muted-inline').trigger('click')
    expect(pane.emitted('toggle-mute')).toHaveLength(1)
  })
})
