// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { defineComponent, h, withDirectives, ref, nextTick } from 'vue'
import { mount } from '@vue/test-utils'

const keys = vi.hoisted(() => ({ map: {} as Record<string, string> }))
vi.mock('../helpKeys', () => ({ helpKey: (cmd: string) => keys.map[cmd] ?? '—' }))

import { vIconTip, ICON_TIP_DELAY_MS, type IconTipValue } from '../iconTip'

function mountButton(value: IconTipValue) {
  const v = ref<IconTipValue>(value)
  const Comp = defineComponent({
    setup: () => () => withDirectives(h('button', { class: 'b' }, '⚙'), [[vIconTip, v.value]]),
  })
  return { wrapper: mount(Comp, { attachTo: document.body }), v }
}

const tip = () => document.querySelector<HTMLElement>('.navide-icon-tip')

describe('vIconTip', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    keys.map = { 'workbench.action.openSettings': '⌘,' }
  })
  afterEach(() => {
    vi.useRealTimers()
    document.body.innerHTML = ''
  })

  it('appears 0.4 s after the pointer rests, with the name, key cap and description', async () => {
    const { wrapper } = mountButton({ label: 'Settings', command: 'workbench.action.openSettings', desc: 'All options' })
    await wrapper.find('.b').trigger('mouseenter')
    vi.advanceTimersByTime(ICON_TIP_DELAY_MS - 1)
    expect(tip()?.hidden ?? true).toBe(true)
    vi.advanceTimersByTime(1)
    expect(tip()!.hidden).toBe(false)
    expect(tip()!.querySelector('.nit-label')!.textContent).toBe('Settings')
    expect(tip()!.querySelector('.nit-key')!.textContent).toBe('⌘,')
    expect(tip()!.querySelector('.nit-desc')!.textContent).toBe('All options')
    expect(wrapper.find('.b').attributes('aria-describedby')).toBe(tip()!.id)
    await wrapper.find('.b').trigger('mouseleave')
    expect(tip()!.hidden).toBe(true)
    wrapper.unmount()
  })

  it('shows on keyboard focus without waiting', async () => {
    const { wrapper } = mountButton({ label: 'Settings', command: 'workbench.action.openSettings' })
    await wrapper.find('.b').trigger('focus')
    expect(tip()!.hidden).toBe(false)
    await wrapper.find('.b').trigger('blur')
    expect(tip()!.hidden).toBe(true)
    wrapper.unmount()
  })

  it('reads the key each time it opens, so a re-bound key shows', async () => {
    const { wrapper } = mountButton({ label: 'Settings', command: 'workbench.action.openSettings' })
    keys.map['workbench.action.openSettings'] = '⌥S'
    await wrapper.find('.b').trigger('focus')
    expect(tip()!.querySelector('.nit-key')!.textContent).toBe('⌥S')
    wrapper.unmount()
  })

  it('leaves out the key cap when the action has no key, and names the button', async () => {
    const { wrapper, v } = mountButton('Minimize')
    expect(wrapper.find('.b').attributes('aria-label')).toBe('Minimize')
    await wrapper.find('.b').trigger('focus')
    expect(tip()!.querySelector('.nit-key')).toBeNull()
    v.value = { label: 'Collapse', command: 'nothing.bound' }
    await nextTick()
    expect(wrapper.find('.b').attributes('aria-label')).toBe('Collapse')
    expect(tip()!.querySelector('.nit-label')!.textContent).toBe('Collapse')
    expect(tip()!.querySelector('.nit-key')).toBeNull()
    wrapper.unmount()
  })
})
