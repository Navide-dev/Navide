// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import BrowserPreview from '../BrowserPreview.vue'
import { useLayoutStore } from '../../layout/useLayoutStore'
import { setContext } from '@navide/plugin-ui/shared'

let wrapper: VueWrapper | undefined
const before = window.agentTeam
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  ;(window as unknown as { agentTeam: unknown }).agentTeam = before
  vi.useRealTimers()
})

function stub(view: {
  url: string; title: string; control: 'agent' | 'user'; state: string
  returning?: { cause: 'idle' | 'request'; seconds: number; note?: string }
} | null) {
  const api = {
    ...before,
    paneBrowserView: vi.fn(async () => (view ? { ...view } : null)),
    paneBrowserEmbed: vi.fn(async () => true),
    paneBrowserClosed: vi.fn(async () => {}),
    paneBrowserHold: vi.fn(async () => { if (view) delete view.returning }),
    paneBrowserShot: vi.fn(async () => ({ dataUrl: 'data:image/jpeg;base64,live' })),
    paneBrowserControl: vi.fn(async (_pane: string, take: boolean) => {
      if (view) view.control = take ? 'user' : 'agent'
      return true
    }),
  }
  ;(window as unknown as { agentTeam: unknown }).agentTeam = api
  return api
}

const items = [
  { src: 'data:image/png;base64,a', caption: 'browser_screenshot · {}' },
  { src: 'data:image/png;base64,b', caption: 'Bash · ego-browser shot' },
]

describe('BrowserPreview', () => {
  it('shows the live picture every second while the turn runs, with where the browser is, stop and take over', async () => {
    vi.useFakeTimers()
    const api = stub({ url: 'http://localhost:5173/checkout', title: 'Checkout', control: 'agent', state: 'running' })
    const stop = vi.fn()
    wrapper = mount(BrowserPreview, { props: { paneId: 'p1', items, index: 0, live: true, stop }, global: { plugins: [i18n] } })
    await flushPromises()
    expect(wrapper.text()).toContain('localhost:5173')
    expect(wrapper.text()).toContain('Checkout')
    expect(wrapper.find('[data-testid="preview-browser-picture"]').attributes('src')).toBe('data:image/jpeg;base64,live')
    expect(api.paneBrowserShot).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1000)
    expect(api.paneBrowserShot).toHaveBeenCalledTimes(2)
    await wrapper.find('[data-testid="preview-browser-stop"]').trigger('click')
    expect(stop).toHaveBeenCalled()
    const control = wrapper.find('[data-testid="preview-browser-control"]')
    expect(control.text()).toBe(i18n.global.t('preview.browser.take-over'))
    await control.trigger('click')
    await flushPromises()
    expect(api.paneBrowserControl).toHaveBeenCalledWith('p1', true)
    expect(wrapper.find('[data-testid="preview-browser-control"]').text()).toBe(i18n.global.t('preview.browser.give-back'))
    await wrapper.find('[data-testid="preview-browser-control"]').trigger('click')
    await flushPromises()
    expect(api.paneBrowserControl).toHaveBeenLastCalledWith('p1', false)
  })

  it('pages through the turn\'s screenshots once the turn is done, and captures nothing', async () => {
    const api = stub(null)
    wrapper = mount(BrowserPreview, { props: { paneId: 'p1', items, index: 1, live: false }, global: { plugins: [i18n] } })
    await flushPromises()
    expect(api.paneBrowserShot).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="preview-browser-stop"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="preview-browser-control"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="preview-browser-picture"]').attributes('src')).toBe('data:image/png;base64,b')
    await wrapper.find('[data-testid="preview-image-prev"]').trigger('click')
    expect(wrapper.find('[data-testid="preview-browser-picture"]').attributes('src')).toBe('data:image/png;base64,a')
    expect(wrapper.text()).toContain('1 / 2')
  })

  it('opens at half the window and gives the width back when it closes, unless it was dragged', async () => {
    stub(null)
    const layout = useLayoutStore()
    layout.setSlotSize('right', 300)
    Object.defineProperty(window, 'innerWidth', { value: 1280, configurable: true })
    wrapper = mount(BrowserPreview, { props: { paneId: 'p1', items, index: 0, live: false }, global: { plugins: [i18n] } })
    expect(layout.layout.value.slots.right.size).toBe(640)
    wrapper.unmount()
    wrapper = undefined
    expect(layout.layout.value.slots.right.size).toBe(300)
    wrapper = mount(BrowserPreview, { props: { paneId: 'p1', items, index: 0, live: false }, global: { plugins: [i18n] } })
    layout.setSlotSize('right', 700)
    wrapper.unmount()
    wrapper = undefined
    expect(layout.layout.value.slots.right.size).toBe(700)
    layout.setSlotSize('right', 300)
  })

  it('puts the real page in the frame only while taken over, and moves it aside under a dialog', async () => {
    const view = { url: 'https://shop.test/', title: 'Shop', control: 'agent' as const, state: 'running' }
    const api = stub(view)
    const rect = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({ left: 700, top: 120, width: 600, height: 500, right: 1300, bottom: 620, x: 700, y: 120, toJSON: () => ({}) } as DOMRect)
    const frames = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => { queueMicrotask(() => cb(0)); return 1 })
    try {
      wrapper = mount(BrowserPreview, { props: { paneId: 'p1', items, index: 0, live: true }, global: { plugins: [i18n] } })
      await flushPromises()
      expect(api.paneBrowserEmbed).not.toHaveBeenCalled()
      await wrapper.find('[data-testid="preview-browser-control"]').trigger('click')
      await flushPromises()
      expect(api.paneBrowserEmbed).toHaveBeenLastCalledWith('p1', { x: 700, y: 120, width: 600, height: 500 })
      setContext('modalOpen', true)
      await flushPromises()
      expect(api.paneBrowserEmbed).toHaveBeenLastCalledWith('p1', null)
      setContext('modalOpen', false)
      await flushPromises()
      expect(api.paneBrowserEmbed).toHaveBeenLastCalledWith('p1', { x: 700, y: 120, width: 600, height: 500 })
      await wrapper.find('[data-testid="preview-browser-control"]').trigger('click')
      await flushPromises()
      expect(api.paneBrowserControl).toHaveBeenLastCalledWith('p1', false)
      expect(api.paneBrowserEmbed).toHaveBeenLastCalledWith('p1', null)
    } finally {
      rect.mockRestore()
      frames.mockRestore()
      setContext('modalOpen', false)
    }
  })

  it('shows the countdown and stops it on "not yet"', async () => {
    const api = stub({ url: 'https://shop.test/', title: 'Shop', control: 'user', state: 'running', returning: { cause: 'idle', seconds: 4 } })
    wrapper = mount(BrowserPreview, { props: { paneId: 'p1', items, index: 0, live: true }, global: { plugins: [i18n] } })
    await flushPromises()
    expect(wrapper.find('[data-testid="preview-browser-returning"]').text()).toBe(i18n.global.t('preview.browser.returning-idle', { n: 4 }))
    await wrapper.find('[data-testid="preview-browser-hold"]').trigger('click')
    await flushPromises()
    expect(api.paneBrowserHold).toHaveBeenCalledWith('p1')
    expect(wrapper.find('[data-testid="preview-browser-returning"]').exists()).toBe(false)
    expect(wrapper.text()).toContain(i18n.global.t('preview.browser.taken-hint'))
  })

  it('taken over after the turn ended, it still shows the countdown and the page going back', async () => {
    vi.useFakeTimers()
    const view: NonNullable<Parameters<typeof stub>[0]> = { url: 'https://shop.test/', title: 'Shop', control: 'agent', state: 'running' }
    const api = stub(view)
    wrapper = mount(BrowserPreview, { props: { paneId: 'p1', items, index: 0, live: false }, global: { plugins: [i18n] } })
    await flushPromises()
    const control = () => wrapper!.find('[data-testid="preview-browser-control"]').text()
    await wrapper.find('[data-testid="preview-browser-control"]').trigger('click')
    await flushPromises()
    expect(control()).toBe(i18n.global.t('preview.browser.give-back'))
    view.returning = { cause: 'idle', seconds: 5 }
    await vi.advanceTimersByTimeAsync(1000)
    expect(wrapper.find('[data-testid="preview-browser-returning"]').text()).toBe(i18n.global.t('preview.browser.returning-idle', { n: 5 }))
    expect(wrapper.find('[data-testid="preview-browser-hold"]').exists()).toBe(true)
    view.control = 'agent'
    delete view.returning
    await vi.advanceTimersByTimeAsync(1000)
    expect(control()).toBe(i18n.global.t('preview.browser.take-over'))
    const reads = api.paneBrowserView.mock.calls.length
    await vi.advanceTimersByTimeAsync(5000)
    expect(api.paneBrowserView.mock.calls.length).toBe(reads)
  })

  it.each([
    ['Agent asks to continue: send the form', 'returning-asked-note', { n: 9, note: 'send the form' }],
    ['Agent asks to continue', 'returning-asked', { n: 9 }],
  ])('says what the agent wants to do (%s)', async (note, key, params) => {
    stub({ url: 'https://shop.test/', title: 'Shop', control: 'user', state: 'running', returning: { cause: 'request', seconds: 9, note } })
    wrapper = mount(BrowserPreview, { props: { paneId: 'p1', items, index: 0, live: true }, global: { plugins: [i18n] } })
    await flushPromises()
    expect(wrapper.find('[data-testid="preview-browser-returning"]').text()).toBe(i18n.global.t(`preview.browser.${key}`, params))
  })

  it.each([['user', 1], ['agent', 0]] as const)('closing it tells the Host only when the person has the page (%s)', async (control, calls) => {
    const api = stub({ url: 'https://shop.test/', title: 'Shop', control, state: 'running' })
    wrapper = mount(BrowserPreview, { props: { paneId: 'p1', items, index: 0, live: true }, global: { plugins: [i18n] } })
    await flushPromises()
    await wrapper.find('.bp-x').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(api.paneBrowserClosed).toHaveBeenCalledTimes(calls)
  })

  it('closes from its own header', async () => {
    stub(null)
    wrapper = mount(BrowserPreview, { props: { paneId: 'p1', items, index: 0, live: false }, global: { plugins: [i18n] } })
    await wrapper.find('.bp-x').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })
})
