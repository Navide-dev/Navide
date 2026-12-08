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

  // Placement is CSS (no layout in happy-dom): pin it. The top-right corner
  // holds the title bar buttons in every window, so the stack never goes there.
  it('stacks toasts bottom-right, above the main window\'s grid layout bar and status bar', () => {
    const css = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/NotificationHost.vue'), 'utf8')
    const stack = css.match(/\n\.toast-stack \{[^}]*\}/)![0]
    expect(stack).toContain('bottom: 16px;')
    expect(stack).toContain('right: 16px;')
    expect(stack).not.toMatch(/\btop:/)
    expect(css).toMatch(/body:has\(\.app\) \.toast-stack \{\s*bottom: calc\(8px \+ 30px \+ 16px\);/)
    expect(css).toMatch(/body:has\(\.app > \.statusbar\) \.toast-stack \{\s*bottom: calc\(24px \+ 8px \+ 30px \+ 16px\);/)
  })
})
