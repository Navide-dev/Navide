// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMockBackend, withScope } from './mockBackend'

// Switching account in Settings restarts panes behind it. Each took the
// keyboard as it came up, so Esc, or an Enter, meant for Settings went into a
// CLI that could be sitting on a permission prompt.

vi.hoisted(() => {
  const values = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    get length(): number { return values.size },
    key: (i: number) => Array.from(values.keys())[i] ?? null,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, String(value)) },
    removeItem: (key: string) => { values.delete(key) },
    clear: () => { values.clear() },
  })
})

const ctrl = vi.hoisted(() => ({
  applyFit: vi.fn(), sendResizeNow: vi.fn(), requestResizeRedraw: vi.fn(),
  setColsCap: vi.fn(), capCols: vi.fn((cols: number) => cols),
  attachObserver: vi.fn(), dispose: vi.fn(), ackedCols: 80, ackedRows: 24,
}))
vi.mock('../useTerminalResize', () => ({ createResizeController: () => ctrl }))

// Keys reach the terminal the way they do in the app: through the element that
// has the keyboard.
vi.mock('@xterm/xterm', () => {
  const none = { dispose(): void {} }
  class Terminal {
    cols = 80; rows = 24
    options: Record<string, unknown> = {}
    modes = { mouseTrackingMode: 'none' }
    unicode = { activeVersion: '6' }
    textarea = document.createElement('textarea')
    buffer = { active: { type: 'normal', viewportY: 0, baseY: 0, cursorX: 0, cursorY: 0, getLine: () => undefined } }
    loadAddon(): void {}
    open(el: HTMLElement): void { this.textarea.className = 'xterm-helper-textarea'; el.append(this.textarea) }
    attachCustomWheelEventHandler(): void {}
    attachCustomKeyEventHandler(): void {}
    registerLinkProvider(): typeof none { return none }
    onResize(): typeof none { return none }
    onData(h: (data: string) => void): typeof none {
      this.textarea.addEventListener('keydown', (e) => {
        h(({ Enter: '\r', Escape: '\x1b' } as Record<string, string>)[e.key] ?? e.key)
      })
      return none
    }
    onSelectionChange(): typeof none { return none }
    write(_d: string | Uint8Array, cb?: () => void): void { cb?.() }
    focus(): void { this.textarea.focus() }
    writeln(): void {} resize(): void {} select(): void {} clearSelection(): void {}
    hasSelection(): boolean { return false }
    scrollLines(): void {} scrollToBottom(): void {} dispose(): void {}
  }
  return { Terminal }
})
vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit(): void {}
    proposeDimensions(): { cols: number; rows: number } { return { cols: 80, rows: 24 } }
  },
}))

const { useTerminal } = await import('../useTerminal')
const { claimAutoFocus, setSelectedPaneFocus, yieldPaneFocus } = await import('../../lib/autoFocus')

const scopes: { stop(): void }[] = []

async function startPane(how: 'fresh' | 'reattached', id = 'pane-1', parent: HTMLElement = document.body) {
  const mock = createMockBackend()
  const session = `sess-${id}`
  mock.setResponse('terminal.create', { terminal_session_id: session, pid: 7 })
  mock.setResponse('terminal.reattach', { alive: [session], dead: [], logs: {} })
  const { result, scope } = withScope(() => useTerminal(id, mock.backend))
  scopes.push(scope)
  const el = document.createElement('div')
  el.dataset.paneId = id
  parent.append(el)
  result.mount(el)
  const spawning = result.spawn(how === 'fresh'
    ? { command: 'claude', cwd: '/ws', skipReattach: true }
    : { command: 'claude', cwd: '/ws', resumeKey: id, isResume: true, reattachOnly: true, reattachPtyId: session })
  await vi.advanceTimersByTimeAsync(300)
  await spawning
  await vi.advanceTimersByTimeAsync(0)
  const typed = () => mock.sent.filter((s) => s.type === 'terminal.input')
  return { result, el, typed, hasKeyboard: () => el.contains(document.activeElement) }
}

function press(...keys: string[]): void {
  for (const key of keys) {
    (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }))
  }
}

function openDialog(html: string): HTMLElement {
  const el = document.createElement('div')
  el.innerHTML = html
  document.body.append(el)
  return el
}

const SETTINGS = '<div class="s-overlay nv-modal-overlay"><button>switch</button></div>'

beforeEach(() => { vi.useFakeTimers() })
afterEach(async () => {
  document.querySelectorAll('body > *').forEach((el) => el.remove())
  await vi.advanceTimersByTimeAsync(200)
  setSelectedPaneFocus(() => undefined)
  scopes.splice(0).forEach((s) => s.stop())
  vi.useRealTimers()
  localStorage.clear()
})

describe.each(['fresh', 'reattached'] as const)('a %s pane coming up', (how) => {
  it('takes the keyboard when nothing covers it', async () => {
    const pane = await startPane(how)
    expect(pane.hasKeyboard()).toBe(true)
    press('Enter')
    await vi.advanceTimersByTimeAsync(100)
    expect(pane.typed().length).toBeGreaterThan(0)
  })

  it('gets no key while Settings is open', async () => {
    const dialog = openDialog(SETTINGS)
    dialog.querySelector('button')!.focus()
    const pane = await startPane(how)
    press('Enter', '1', 'Escape', 'a')
    await vi.advanceTimersByTimeAsync(1_000)
    expect(pane.typed()).toEqual([])
    expect(dialog.contains(document.activeElement)).toBe(true)
  })

  it('takes the keyboard when it is inside the dialog itself', async () => {
    const dialog = openDialog('<div class="pm-overlay" role="dialog" aria-modal="true"></div>')
    const pane = await startPane(how, 'pane-1', dialog.firstElementChild as HTMLElement)
    expect(pane.hasKeyboard()).toBe(true)
  })

  it('gets no key when the button that was pressed has gone too', async () => {
    openDialog(SETTINGS)
    const pane = await startPane(how)
    press('Enter', '1', 'Escape', 'a')
    await vi.advanceTimersByTimeAsync(1_000)
    expect(pane.typed()).toEqual([])
  })
})

describe('once the dialog closes', () => {
  it('typing goes to the selected pane, not the one that came up last', async () => {
    const dialog = openDialog(SETTINGS)
    const selected = await startPane('fresh', 'selected')
    const other = await startPane('fresh', 'other')
    setSelectedPaneFocus(() => selected.result.focus)
    dialog.remove()
    await vi.advanceTimersByTimeAsync(200)
    expect(selected.hasKeyboard()).toBe(true)
    press('a')
    await vi.advanceTimersByTimeAsync(100)
    expect(selected.typed().length).toBeGreaterThan(0)
    expect(other.typed()).toEqual([])
  })

  it('leaves the keyboard where the user has put it since', async () => {
    const dialog = openDialog(SETTINGS)
    const pane = await startPane('fresh')
    const search = document.createElement('input')
    document.body.append(search)
    dialog.remove()
    search.focus()
    await vi.advanceTimersByTimeAsync(200)
    expect(pane.hasKeyboard()).toBe(false)
    expect(document.activeElement).toBe(search)
  })
})

describe('Settings opened by shortcut, with the keyboard in a pane', () => {
  it('no key reaches the pane, and closing gives the keyboard back', async () => {
    const pane = await startPane('fresh')
    expect(pane.hasKeyboard()).toBe(true)
    const dialog = openDialog(SETTINGS)
    yieldPaneFocus()
    press('Enter', '1', 'Escape', 'a')
    await vi.advanceTimersByTimeAsync(1_000)
    expect(pane.typed()).toEqual([])
    dialog.remove()
    await vi.advanceTimersByTimeAsync(200)
    expect(pane.hasKeyboard()).toBe(true)
    press('a')
    await vi.advanceTimersByTimeAsync(100)
    expect(pane.typed().length).toBeGreaterThan(0)
  })

  /** The Formatted view's box, over the terminal in the same pane. */
  function typingInFormatted(pane: { el: HTMLElement }): { box: HTMLTextAreaElement; keys: string[] } {
    const box = document.createElement('textarea')
    const keys: string[] = []
    box.className = 'rich-composer-input'
    box.value = 'half a line'
    box.addEventListener('keydown', (e) => { keys.push(e.key) })
    pane.el.append(box)
    box.focus()
    return { box, keys }
  }

  it('the Formatted view: no key reaches its box, and closing returns to that box', async () => {
    const pane = await startPane('fresh')
    setSelectedPaneFocus(() => pane.result.focus)
    const { box, keys } = typingInFormatted(pane)
    const dialog = openDialog(SETTINGS)
    yieldPaneFocus()
    press('Enter', '1', 'Escape')
    await vi.advanceTimersByTimeAsync(1_000)
    expect(keys).toEqual([])
    expect(pane.typed()).toEqual([])
    dialog.remove()
    await vi.advanceTimersByTimeAsync(200)
    expect(document.activeElement).toBe(box)
    expect(box.value).toBe('half a line')
  })

  it('the Formatted view: a pane replaced meanwhile gets the keyboard itself', async () => {
    const old = await startPane('fresh', 'old')
    setSelectedPaneFocus(() => old.result.focus)
    typingInFormatted(old)
    const dialog = openDialog(SETTINGS)
    yieldPaneFocus()
    old.el.remove()
    const next = await startPane('fresh', 'next')
    setSelectedPaneFocus(() => next.result.focus)
    dialog.remove()
    await vi.advanceTimersByTimeAsync(200)
    expect(next.hasKeyboard()).toBe(true)
  })

  it('a card in the pane: Enter does not reach it, and it has the keyboard again after', async () => {
    const pane = await startPane('fresh')
    const card = document.createElement('div')
    card.tabIndex = 0
    const keys: string[] = []
    card.addEventListener('keydown', (e) => { keys.push(e.key) })
    pane.el.append(card)
    card.focus()
    const dialog = openDialog(SETTINGS)
    yieldPaneFocus()
    press('Enter', '1')
    expect(keys).toEqual([])
    dialog.remove()
    await vi.advanceTimersByTimeAsync(200)
    expect(document.activeElement).toBe(card)
  })

  it('leaves a keyboard that is not in a pane alone', () => {
    const search = document.createElement('input')
    document.body.append(search)
    search.focus()
    openDialog(SETTINGS)
    yieldPaneFocus()
    expect(document.activeElement).toBe(search)
  })

  it('SettingsModal does it as it opens', () => {
    const modal = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/SettingsModal.vue'), 'utf8')
    expect(modal).toMatch(/onMounted\(\(\) => \{\n  yieldPaneFocus\(\)\n/)
  })
})

describe('coming back to the window', () => {
  /** The keyboard was in the pane when another app came to the front. */
  async function away() {
    const pane = await startPane('fresh')
    const front = vi.spyOn(document, 'hasFocus').mockReturnValue(false)
    ;(document.activeElement as HTMLElement).blur()
    return { pane, back: () => { front.mockRestore(); window.dispatchEvent(new Event('focus')) } }
  }

  it('the pane has the keyboard at once when nothing covers it', async () => {
    const { pane, back } = await away()
    back()
    expect(pane.hasKeyboard()).toBe(true)
  })

  it('no key reaches the pane when Settings opened meanwhile, until it closes', async () => {
    const { pane, back } = await away()
    const dialog = openDialog(SETTINGS)
    yieldPaneFocus()
    back()
    press('Enter', '1', 'Escape', 'a')
    await vi.advanceTimersByTimeAsync(1_000)
    expect(pane.typed()).toEqual([])
    dialog.remove()
    await vi.advanceTimersByTimeAsync(200)
    expect(pane.hasKeyboard()).toBe(true)
  })
})

describe('what counts as covering the panes', () => {
  it.each([
    ['Navide Cloud', '<div class="s-overlay nv-modal-overlay acct-overlay"></div>'],
    ['the CLI switch', '<div class="pcs-dialog" role="dialog" aria-modal="true"></div>'],
    ['a confirmation or the import check', '<div role="alertdialog" aria-modal="true"></div>'],
    ['the workspace chooser', '<div class="welcome-overlay welcome-overlay--modal"></div>'],
    ['the rename box', '<div class="stall-overlay"><input></div>'],
  ])('%s does', (_name, html) => {
    openDialog(html)
    const focus = vi.fn()
    claimAutoFocus(focus)
    expect(focus).not.toHaveBeenCalled()
  })

  it.each([
    ['a closed dialog kept in the page', '<div class="nv-modal-overlay" style="display: none;"><p aria-modal="true"></p></div>'],
    ['a popover', '<div role="dialog"></div>'],
    ['a prompt beside the panes', '<div role="dialog" aria-modal="false"></div>'],
  ])('%s does not', (_name, html) => {
    openDialog(html)
    const focus = vi.fn()
    claimAutoFocus(focus)
    expect(focus).toHaveBeenCalledOnce()
  })
})

describe('App.vue, when the selected pane is replaced', () => {
  // App.vue is not practical to mount (see App.historyFocusPane.test.ts).
  const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

  it('claims the keyboard through the same check, and names the selected pane', () => {
    const start = app.indexOf('watch(focusPaneId, (id) => {')
    const watcher = app.slice(start, app.indexOf('\n})', start))
    expect(watcher).toContain('claimAutoFocus(() => paneRefs[id]?.focus?.())')
    expect(app).toMatch(/setSelectedPaneFocus\(\(\) => paneRefs\[effectiveFocusPaneId\.value \?\? ''\]\?\.focus\)/)
  })

  it('a pane woken from its placeholder claims it the same way', () => {
    expect(app).toContain('claimAutoFocus(() => { paneRefs[entry.paneId]?.focus?.() })')
    expect(app).toContain('claimAutoFocus(() => { paneRefs[plan.targetId]?.focus?.() })')
  })

  it('an answer the pipeline gave by itself claims it the same way; the user\'s own does not', () => {
    expect(app).toContain('if (automatic) claimAutoFocus(() => ref?.focus?.())\n  else ref?.focus?.()')
  })
})
