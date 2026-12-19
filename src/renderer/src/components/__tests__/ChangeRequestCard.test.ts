// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { reactive } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import ChangeRequestCard from '../ChangeRequestCard.vue'
import type { ChangeRequestEntry } from '../../composables/useChangeRequests'

function entry(over: Partial<ChangeRequestEntry> = {}): ChangeRequestEntry {
  return reactive({
    request: {
      request_id: 'r1',
      kind: 'plan.pin',
      status: 'pending',
      created_at: Date.now() / 1000 - 180,
      expires_at: Date.now() / 1000 + 600,
      items: [{ id: 'a' }, { id: 'b' }],
      card: {
        'zh-TW': {
          title: 'lead 想釘選 1 個計畫、取消釘選 1 個計畫，要執行嗎？',
          lines: [],
          items: [{ id: 'a', lines: ['Alpha'], group: '釘選：' }, { id: 'b', lines: ['Beta', '新名稱：B'], group: '取消釘選：' }],
        },
        en: { title: 'lead wants to pin 1 plan and unpin 1 plan. Go ahead?', lines: ['extra'], items: [{ id: 'a', lines: ['Alpha'] }, { id: 'b', lines: ['Beta'] }] },
      },
    },
    selected: ['a', 'b'],
    expanded: true,
    busy: false,
    error: '',
    ...over,
  }) as ChangeRequestEntry
}

function actions() {
  return { toggleItem: vi.fn(), toggleList: vi.fn(), decide: vi.fn(async () => {}) }
}

describe('ChangeRequestCard', () => {
  let wrapper: VueWrapper | undefined
  const previousLocale = i18n.global.locale.value
  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    i18n.global.locale.value = previousLocale
  })

  function mountCard(e: ChangeRequestEntry, a = actions(), variant: 'pane' | 'bell' = 'pane') {
    wrapper = mount(ChangeRequestCard, { props: { entry: e, actions: a, variant }, global: { plugins: [i18n] } })
    return { wrapper, a }
  }

  it.each(['pane', 'bell'] as const)('offers to open the document a request is about (%s)', async (variant) => {
    i18n.global.locale.value = 'zh-TW'
    const openPlansWindow = vi.fn(async () => ({ ok: true }))
    vi.stubGlobal('agentTeam', { openPlansWindow })
    try {
      const e = entry()
      e.request.items = [{ id: 'a', detail: { open_document: { workspace_path: '/ws', rel_path: '.agent-team/plans/p.html' } } }]
      const { wrapper } = mountCard(e, actions(), variant)
      await wrapper.get('[data-act="open-document"]').trigger('click')
      expect(wrapper.get('[data-act="open-document"]').text()).toBe('開啟文件')
      expect(openPlansWindow).toHaveBeenCalledWith({ workspace_path: '/ws', rel_path: '.agent-team/plans/p.html' })
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('has no "Open document" when a request is about none', () => {
    const { wrapper } = mountCard(entry())
    expect(wrapper.find('[data-act="open-document"]').exists()).toBe(false)
  })

  it('shows the chat card words in the UI language, with the sub-lines', () => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(entry())
    expect(wrapper.text()).toContain('lead 想釘選 1 個計畫、取消釘選 1 個計畫，要執行嗎？')
    expect(wrapper.findAll('.cr-group').map((g) => g.text())).toEqual(['釘選：', '取消釘選：'])
    expect(wrapper.find('.cr-item-line').text()).toBe('新名稱：B')
    expect(wrapper.get('[data-act="approve"]').text()).toBe('執行（2 項）')
    expect(wrapper.get('[data-act="reject"]').text()).toBe('不要')
    i18n.global.locale.value = 'fr-FR'
    return wrapper.vm.$nextTick().then(() => {
      expect(wrapper.text()).toContain('lead wants to pin 1 plan and unpin 1 plan. Go ahead?')
      expect(wrapper.text()).toContain('extra')
    })
  })

  it('asks the list to tick, fold and decide', async () => {
    const e = entry()
    const { wrapper, a } = mountCard(e)
    await wrapper.get('input[data-item-id="b"]').trigger('change')
    expect(a.toggleItem).toHaveBeenCalledWith('r1', 'b')
    await wrapper.get('[data-act="toggle-list"]').trigger('click')
    expect(a.toggleList).toHaveBeenCalledWith('r1')
    await wrapper.get('[data-act="approve"]').trigger('click')
    expect(a.decide).toHaveBeenCalledWith('r1', true)
    await wrapper.get('[data-act="reject"]').trigger('click')
    expect(a.decide).toHaveBeenCalledWith('r1', false)
  })

  it('counts the ticked items and cannot go ahead with none', async () => {
    i18n.global.locale.value = 'en-US'
    const e = entry({ selected: [] })
    const { wrapper } = mountCard(e)
    const approve = wrapper.get('[data-act="approve"]')
    expect(approve.text()).toBe('Go ahead (0)')
    expect(approve.attributes('disabled')).toBeDefined()
    e.selected = ['a']
    await wrapper.vm.$nextTick()
    expect(wrapper.get('[data-act="approve"]').attributes('disabled')).toBeUndefined()
  })

  it('folds the list and shows an error', async () => {
    i18n.global.locale.value = 'en-US'
    const { wrapper } = mountCard(entry({ expanded: false, error: 'failed' }))
    expect(wrapper.find('.cr-items').exists()).toBe(false)
    expect(wrapper.get('[data-act="toggle-list"]').text()).toBe('Show list')
    expect(wrapper.get('[data-testid="change-request-error"]').text()).toBe(i18n.global.t('change-card.error-failed'))
    expect(wrapper.get('[data-act="reject"]').attributes('disabled')).toBeDefined()
  })

  it('says why a change failed when the user can do something about it', () => {
    for (const [reason, key] of [
      ['PLUGIN_UPDATE_REQUIRED', 'change-card.reason-plugin-update-required'],
      ['PLUGIN_TOOL_UNAVAILABLE', 'change-card.reason-plugin-tool-unavailable'],
      ['OTHER', 'change-card.error-failed'],
      ['', 'change-card.error-failed'],
    ]) {
      const { wrapper } = mountCard(entry({ error: 'failed', reason }))
      expect(wrapper.get('[data-testid="change-request-error"]').text()).toBe(i18n.global.t(key))
      wrapper.unmount()
    }
  })

  it('shows its age in the bell', () => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(entry(), actions(), 'bell')
    expect(wrapper.get('[data-testid="change-request-age"]').text()).toBe('3 分鐘前')
  })
})
