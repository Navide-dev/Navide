// @vitest-environment happy-dom
// The phones page's widget switch: a UI setting where only an explicit false
// is off, a count that is shown only when it is known, and a note while off.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

const store = vi.hoisted(() => ({ values: {} as Record<string, unknown>, set: [] as [string, unknown][] }))
vi.mock('@navide/plugin-ui/shared', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@navide/plugin-ui/shared')>()),
  settingsGet: (key: string, fallback: unknown) => (key in store.values ? store.values[key] : fallback),
  settingsSet: (key: string, value: unknown) => { store.set.push([key, value]); store.values[key] = value },
  onSettingsChanged: () => () => {},
}))

import { i18n } from '@navide/plugin-ui/foundation'
import AccountPhones from '../AccountPhones.vue'

const KEY = 'agentTeam.agentWidgets.enabled'
const t = i18n.global.t
let wrapper: VueWrapper | undefined
beforeEach(() => {
  store.values = {}
  store.set = []
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

function mountPage(props: Record<string, unknown> = {}, slot?: string) {
  wrapper = mount(AccountPhones, {
    props,
    slots: slot ? { default: slot } : {},
    global: { plugins: [i18n] },
  })
  return wrapper
}

describe('agent widgets on the phones page', () => {
  it('is on when the setting was never touched', () => {
    mountPage()
    expect(wrapper!.find('[data-widgets-switch]').attributes('aria-checked')).toBe('true')
    expect(wrapper!.find('[data-widgets-off]').exists()).toBe(false)
  })

  for (const value of [true, 'false', 0, null]) {
    it(`treats ${JSON.stringify(value)} as on — only false turns it off`, () => {
      store.values[KEY] = value
      mountPage()
      expect(wrapper!.find('[data-widgets-switch]').attributes('aria-checked')).toBe('true')
    })
  }

  it('is off for an explicit false, and says what that means', () => {
    store.values[KEY] = false
    mountPage()
    expect(wrapper!.find('[data-widgets-switch]').attributes('aria-checked')).toBe('false')
    expect(wrapper!.find('[data-widgets-off]').text()).toBe(t('account.widgets.off-note'))
  })

  it('writes the setting when switched, both ways', async () => {
    mountPage()
    await wrapper!.find('[data-widgets-switch]').trigger('click')
    expect(store.set).toEqual([[KEY, false]])
    expect(wrapper!.find('[data-widgets-off]').exists()).toBe(true)
    await wrapper!.find('[data-widgets-switch]').trigger('click')
    expect(store.set).toEqual([[KEY, false], [KEY, true]])
    expect(wrapper!.find('[data-widgets-off]').exists()).toBe(false)
  })

  it('hides the count until it is known', () => {
    mountPage()
    expect(wrapper!.find('[data-widget-count]').exists()).toBe(false)
  })

  it('shows the count when it is, and uses it in the off note', () => {
    store.values[KEY] = false
    mountPage({ widgetCount: 3 })
    expect(wrapper!.find('[data-widget-count]').text()).toContain(t('account.widgets.count', { count: 3 }))
    expect(wrapper!.find('[data-widgets-off]').text()).toBe(t('account.widgets.off-note-count', { count: 3 }))
  })

  it('keeps a place above for the phone app section', () => {
    mountPage({}, '<section data-slot-probe>phones</section>')
    const html = wrapper!.html()
    expect(html.indexOf('data-slot-probe')).toBeGreaterThan(-1)
    expect(html.indexOf('data-slot-probe')).toBeLessThan(html.indexOf('data-widgets-switch'))
  })
})

describe('the server cap on the phones page', () => {
  it('has no count in the heading when the server sends no caps', () => {
    mountPage()
    expect(wrapper!.find('[data-page-cap]').exists()).toBe(false)
  })

  it('counts this account\'s phones and says when the cap is full', () => {
    mountPage({ limits: { phones: { used: 10, max: 10 } } })
    expect(wrapper!.find('[data-page-cap]').text()).toBe(t('account.limits.mine-phones', { used: 10, max: 10 }))
    expect(wrapper!.find('[data-limit-full="phones"]').text()).toContain(t('account.limits.phones-full-page'))
  })
})

describe('the recovery code entry on the phones page', () => {
  it('is always there and asks the window to open the code dialog', async () => {
    mountPage()
    const entry = wrapper!.find('[data-recovery-entry]')
    expect(entry.text()).toContain(t('account.recovery.entry-title'))
    await entry.find('[data-act="enter-recovery"]').trigger('click')
    expect(wrapper!.emitted('enter-recovery')).toHaveLength(1)
  })
})
