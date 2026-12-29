// @vitest-environment happy-dom
// NotifyPanel — the status-bar notifications popover: two switches bound to
// the same settings as Settings → Notifications, the permission status, and a
// way into that Settings page.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { nextTick } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import NotifyPanel from '../NotifyPanel.vue'
import type { ChangeRequestActions, ChangeRequestEntry } from '../../composables/useChangeRequests'

function mountPanel(props: Partial<{
  systemNotify: boolean
  notifySound: boolean
  permissionStatus: string
  changeRequests: ChangeRequestEntry[]
  changeRequestActions: ChangeRequestActions
}> = {}): VueWrapper {
  return mount(NotifyPanel, {
    props: { systemNotify: true, notifySound: true, permissionStatus: 'granted', ...props },
    global: { plugins: [i18n] },
    attachTo: document.body,
  })
}

describe('NotifyPanel', () => {
  let wrapper: VueWrapper | undefined
  const previousLocale = i18n.global.locale.value
  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    i18n.global.locale.value = previousLocale
  })

  it('shows both switches in their current state', () => {
    wrapper = mountPanel({ systemNotify: true, notifySound: false })
    const switches = wrapper.findAll('[role="switch"]')
    expect(switches).toHaveLength(2)
    expect(switches[0].attributes('aria-checked')).toBe('true')
    expect(switches[1].attributes('aria-checked')).toBe('false')
  })

  it('asks to flip each setting on its own', async () => {
    wrapper = mountPanel({ systemNotify: true, notifySound: false })
    const switches = wrapper.findAll('[role="switch"]')
    await switches[0].trigger('click')
    await switches[1].trigger('click')
    expect(wrapper.emitted('update:systemNotify')).toEqual([[false]])
    expect(wrapper.emitted('update:notifySound')).toEqual([[true]])
  })

  it('links to Settings → Notifications', async () => {
    wrapper = mountPanel()
    await wrapper.get('[data-act="open-settings"]').trigger('click')
    expect(wrapper.emitted('open-settings')).toHaveLength(1)
  })

  it('shows the permission status, flagged when the system denied it', () => {
    i18n.global.locale.value = 'en-US'
    wrapper = mountPanel({ permissionStatus: 'denied' })
    const perm = wrapper.get('[data-row="permission"]')
    expect(perm.classes()).toContain('nt-denied')
    expect(perm.text()).toContain(i18n.global.t('settings.general.notify-permission-status.denied'))
  })

  it('hides the permission status where there is none', () => {
    wrapper = mountPanel({ permissionStatus: 'not-applicable' })
    expect(wrapper.find('[data-row="permission"]').exists()).toBe(false)
  })

  it('closes on Escape and on the close button', async () => {
    wrapper = mountPanel()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await wrapper.get('[data-act="close"]').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(2)
  })

  it('lists the changes waiting for an answer above its settings', () => {
    const entry: ChangeRequestEntry = {
      request: {
        request_id: 'r1', kind: 'scheduler.remove', status: 'pending', created_at: Date.now() / 1000,
        expires_at: Date.now() / 1000 + 600, items: [{ id: 'a' }],
        card: { en: { title: 'lead wants to delete a schedule. Go ahead?', lines: [], items: [{ id: 'a', lines: ['Nightly'] }] } },
      },
      selected: ['a'], expanded: true, busy: false, error: '',
    }
    const actions = { toggleItem: () => {}, toggleList: () => {}, decide: async () => {}, showPane: () => {}, askingPane: () => 'p1', paneName: () => '' }
    wrapper = mountPanel({ changeRequests: [entry], changeRequestActions: actions })
    expect(wrapper.get('[data-testid="notify-request-count"]').text()).toBe('1')
    const list = wrapper.get('[data-testid="notify-requests"]')
    expect(list.findAll('[data-testid="change-request-card"]')).toHaveLength(1)
    // The settings stay below it, unchanged.
    expect(wrapper.findAll('[role="switch"]')).toHaveLength(2)
  })

  it('leaves out a card it cannot draw, says so, and draws the others', async () => {
    const entry = (id: string, card: unknown): ChangeRequestEntry => ({
      request: {
        request_id: id, kind: 'scheduler.remove', status: 'pending', created_at: Date.now() / 1000,
        expires_at: Date.now() / 1000 + 600, items: [{ id: 'a' }], card: { en: card },
      },
      selected: ['a'], expanded: true, busy: false, error: '',
    }) as ChangeRequestEntry
    const good = { title: 'lead wants to delete a schedule. Go ahead?', lines: [], items: [{ id: 'a', lines: ['Nightly'] }] }
    const decide = vi.fn(async () => {})
    const actions = { toggleItem: () => {}, toggleList: () => {}, decide, showPane: () => {}, askingPane: () => 'p1', paneName: () => '' }
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      // A card whose list is not a list: its template cannot be drawn.
      wrapper = mountPanel({
        changeRequests: [entry('r1', good), entry('bad', { title: 'x', lines: [], items: null }), entry('r3', good)],
        changeRequestActions: actions,
      })
      await nextTick()
      const cards = wrapper.findAll('[data-testid="change-request-card"]')
      expect(cards.map((card) => card.attributes('data-request-id'))).toEqual(['r1', 'r3'])
      expect(wrapper.get('[data-testid="notify-requests-unshown"]').text()).toBe('Some notices could not be shown.')
      await cards[1].get('[data-act="approve"]').trigger('click')
      expect(decide).toHaveBeenCalledWith('r3', true)
      // The settings stay below, and the popover still closes.
      expect(wrapper.findAll('[role="switch"]')).toHaveLength(2)
      await wrapper.get('[data-act="close"]').trigger('click')
      expect(wrapper.emitted('close')).toHaveLength(1)
    } finally {
      logged.mockRestore()
    }
  })

  it('tells a card that cannot be drawn from other failures, in a build as in development', () => {
    // A build names the failure by its number at the end of an address; the
    // panel's own rule is read from its source, since a test runs the
    // development form only.
    const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/NotifyPanel.vue'), 'utf8')
    const literal = source.match(/const DRAW_FAILURE = \/(.+)\/\n/)
    expect(literal).not.toBeNull()
    const drawFailure = new RegExp(literal![1])
    const built = (code: number): string => `https://vuejs.org/error-reference/#runtime-${code}`
    // Setup, render and component update.
    for (const code of [0, 1, 15]) expect(drawFailure.test(built(code)), String(code)).toBe(true)
    for (const words of ['setup function', 'render function', 'component update']) expect(drawFailure.test(words), words).toBe(true)
    // Every other number, the ones that begin or end like those three included.
    for (let code = 2; code <= 30; code++) {
      if (code !== 15) expect(drawFailure.test(built(code)), String(code)).toBe(false)
    }
    for (const code of [100, 101, 110, 115, 150, 151]) expect(drawFailure.test(built(code)), String(code)).toBe(false)
    for (const words of ['native event handler', 'component event handler', 'watcher callback', 'mounted hook', 'scheduler flush']) {
      expect(drawFailure.test(words), words).toBe(false)
    }
  })

  it('says nothing of the kind while every card draws', () => {
    wrapper = mountPanel({ changeRequests: [] })
    expect(wrapper.find('[data-testid="notify-requests-unshown"]').exists()).toBe(false)
  })

  it('shows no list or count while nothing waits', () => {
    wrapper = mountPanel({ changeRequests: [] })
    expect(wrapper.find('[data-testid="notify-requests"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="notify-request-count"]').exists()).toBe(false)
  })
})
