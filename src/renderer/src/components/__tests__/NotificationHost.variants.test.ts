// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { useNotify } from '@navide/plugin-ui/foundation'
import NotificationHost from '../NotificationHost.vue'

function clear(): void {
  const { toasts, dismissToast } = useNotify()
  for (const t of [...toasts.value]) dismissToast(t.id)
}

describe('NotificationHost toast variants', () => {
  afterEach(() => {
    clear()
    document.body.innerHTML = ''
  })

  it('renders plain info / success / error toasts exactly as before', async () => {
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    useNotify().toast('a', { type: 'info' })
    useNotify().toast('b', { type: 'success' })
    useNotify().toast('c', { type: 'error' })
    await flushPromises()
    const toasts = Array.from(document.querySelectorAll('.toast'))
    expect(toasts.map((el) => el.className)).toEqual(['toast info', 'toast success', 'toast error'])
    expect(toasts.map((el) => el.querySelector('.toast-icon')?.textContent)).toEqual(['ℹ', '✓', '✕'])
    expect(toasts.map((el) => el.children.length)).toEqual([2, 2, 2])
    expect(document.querySelector('.toast-band')).toBeNull()
    wrapper.unmount()
  })

  it('renders an external toast as a solid band with its title and icon', async () => {
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    useNotify().toast('Message from telegram:alice delivered to “notify”', {
      variant: 'external', title: 'Telegram · alice', icon: '✉', duration: 8000,
    })
    await flushPromises()
    const el = document.querySelector('.toast')!
    expect(el.classList.contains('external')).toBe(true)
    expect(el.querySelector('.toast-band')?.textContent?.trim()).toBe('✉ Telegram · alice')
    expect(el.querySelector('.toast-icon')?.textContent).toBe('✉')
    expect(el.querySelector('.toast-msg')?.textContent).toBe('Message from telegram:alice delivered to “notify”')
    wrapper.unmount()
  })

  it('renders a channel toast with its header band, framed but without the external fill', async () => {
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    useNotify().toast('Message from telegram:alice delivered to “notify”', {
      variant: 'channel', title: 'External channel · Telegram · alice', icon: '✉', duration: 8000,
    })
    await flushPromises()
    const el = document.querySelector('.toast')!
    expect(el.className).toBe('toast info channel titled')
    expect(el.querySelector('.toast-band')?.textContent?.trim()).toBe('✉ External channel · Telegram · alice')
    expect(el.querySelector('.toast-icon')?.textContent).toBe('✉')
    expect(el.querySelector('.toast-msg')?.textContent).toBe('Message from telegram:alice delivered to “notify”')
    wrapper.unmount()
  })

  it('renders a workspace toast with its source header', async () => {
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    useNotify().toast('Instruction from another workspace', { variant: 'workspace', title: 'Other workspace · navide-web', icon: '⇆' })
    await flushPromises()
    const el = document.querySelector('.toast')!
    expect(el.className).toBe('toast info workspace titled')
    expect(el.querySelector('.toast-band')?.textContent?.trim()).toBe('⇆ Other workspace · navide-web')
    wrapper.unmount()
  })

  it('renders a security toast with the shield icon and no header', async () => {
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    useNotify().toast('Navide Guard blocked an action', { type: 'error', variant: 'security', duration: 8000 })
    await flushPromises()
    const el = document.querySelector('.toast')!
    expect(el.className).toBe('toast error security')
    expect(el.querySelector('.toast-icon svg')).not.toBeNull()
    expect(el.querySelector('.toast-band')).toBeNull()
    wrapper.unmount()
  })

  it('renders a second button beside the action, and either one dismisses the toast', async () => {
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    const ran: string[] = []
    useNotify().toast('cleared', {
      duration: 0,
      action: { label: 'Restore', run: () => ran.push('restore') },
      secondaryAction: { label: 'Copy', run: () => ran.push('copy') },
    })
    await flushPromises()
    const buttons = Array.from(document.querySelectorAll<HTMLButtonElement>('.toast .toast-action'))
    expect(buttons.map((b) => b.textContent)).toEqual(['Restore', 'Copy'])
    buttons[1].click()
    await flushPromises()
    expect(ran).toEqual(['copy'])
    expect(document.querySelector('.toast')).toBeNull()
    wrapper.unmount()
  })
  it('runs onClose when the toast itself is clicked, not for its button', async () => {
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    const ran: string[] = []
    const show = () => useNotify().toast('a', { duration: 0, action: { label: 'Go', run: () => ran.push('go') }, onClose: () => ran.push('close') })
    show()
    await flushPromises()
    document.querySelector<HTMLElement>('.toast .toast-action')!.click()
    await flushPromises()
    expect(ran).toEqual(['go'])
    show()
    await flushPromises()
    document.querySelector<HTMLElement>('.toast')!.click()
    await flushPromises()
    expect(ran).toEqual(['go', 'close'])
    expect(document.querySelector('.toast')).toBeNull()
    wrapper.unmount()
  })
  it("puts a titled toast's two buttons on one row and shows its icon once", async () => {
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    useNotify().toast('cleared', {
      duration: 0,
      title: 'Prompt cleared in dev',
      action: { label: 'Restore', run: () => {} },
      secondaryAction: { label: 'Copy', run: () => {} },
    })
    await flushPromises()
    const el = document.querySelector('.toast')!
    const row = el.querySelector('.toast-actions')
    expect(row).not.toBeNull()
    expect(Array.from(row!.querySelectorAll('.toast-action')).map((b) => b.textContent)).toEqual(['Restore', 'Copy'])
    expect((el.textContent ?? '').split('ℹ').length - 1).toBe(1)
    expect(el.querySelector('.toast-band')?.textContent?.trim()).toBe('Prompt cleared in dev')
    wrapper.unmount()
  })

  // No layout in happy-dom: stub the boxes the placement reads.
  function box(el: Element, l: number, t: number, r: number, b: number): void {
    el.getBoundingClientRect = () => ({ left: l, top: t, right: r, bottom: b, width: r - l, height: b - t, x: l, y: t, toJSON: () => ({}) }) as DOMRect
  }

  it('stacks toasts top-right of the pane area, under the tallest header of the top pane row', async () => {
    document.body.innerHTML = `<div class="app"><div class="stage"><div class="stage-tab-bar"></div>
      <div class="pane-header" id="h1"></div><div class="pane-header" id="h2"></div><div class="pane-header" id="h3"></div></div></div>`
    box(document.querySelector('.stage')!, 360, 38, 1244, 836)
    box(document.getElementById('h1')!, 369, 84, 797, 187)
    box(document.getElementById('h2')!, 807, 84, 1235, 149)
    box(document.getElementById('h3')!, 807, 460, 1235, 505) // a lower row: not in the way of the top-right corner
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    useNotify().toast('a')
    await flushPromises()
    const stack = document.querySelector<HTMLElement>('.toast-stack')!
    expect(stack.style.top).toBe('199px')
    expect(stack.style.right).toBe(`${window.innerWidth - 1244 + 12}px`)
    wrapper.unmount()
  })

  it('falls back to under the tab bar when the pane area has no panes', async () => {
    document.body.innerHTML = '<div class="app"><div class="stage"><div class="stage-tab-bar"></div></div></div>'
    box(document.querySelector('.stage')!, 360, 38, 1244, 836)
    box(document.querySelector('.stage-tab-bar')!, 368, 38, 1236, 75)
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    useNotify().toast('a')
    await flushPromises()
    expect(document.querySelector<HTMLElement>('.toast-stack')!.style.top).toBe('87px')
    wrapper.unmount()
  })

  it('goes under the title bar in the editor and plan windows, and keeps the CSS corner elsewhere', async () => {
    document.body.innerHTML = '<div class="ide-titlebar"></div>'
    box(document.querySelector('.ide-titlebar')!, 0, 0, 1000, 36)
    const wrapper = mount(NotificationHost, { attachTo: document.body })
    useNotify().toast('a')
    await flushPromises()
    const stack = document.querySelector<HTMLElement>('.toast-stack')!
    expect(stack.style.top).toBe('48px')
    expect(stack.style.right).toBe('')
    wrapper.unmount()
    const css = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/NotificationHost.vue'), 'utf8')
    const rule = css.match(/\n\.toast-stack \{[^}]*\}/)![0]
    expect(rule).toContain('top: 16px;')
    expect(rule).toContain('right: 16px;')
    expect(rule).not.toMatch(/\bbottom:/)
  })
})
