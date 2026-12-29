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
  return { toggleItem: vi.fn(), toggleList: vi.fn(), decide: vi.fn(async () => {}), showPane: vi.fn(), askingPane: vi.fn((r: ChangeRequestEntry['request']) => r.requester?.pane_id ?? null), paneName: vi.fn((_id: string) => '') }
}

describe('ChangeRequestCard', () => {
  let wrapper: VueWrapper | undefined
  const previousLocale = i18n.global.locale.value
  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    i18n.global.locale.value = previousLocale
  })

  function mountCard(e: ChangeRequestEntry, a = actions(), variant: 'pane' | 'bell' = 'bell') {
    wrapper = mount(ChangeRequestCard, { props: { entry: e, actions: a, variant }, global: { plugins: [i18n] } })
    return { wrapper, a }
  }

  it('offers to open the document a request is about', async () => {
    i18n.global.locale.value = 'zh-TW'
    const openPlansWindow = vi.fn(async () => ({ ok: true }))
    vi.stubGlobal('agentTeam', { openPlansWindow })
    try {
      const e = entry()
      e.request.items = [{ id: 'a', detail: { open_document: { workspace_path: '/ws', rel_path: '.agent-team/plans/p.html' } } }]
      const { wrapper } = mountCard(e)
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
    const { wrapper } = mountCard(entry())
    expect(wrapper.get('[data-testid="change-request-age"]').text()).toBe('3 分鐘前')
  })

  function revokeEntry(over: Partial<ChangeRequestEntry> = {}, card: Record<string, unknown> = {}): ChangeRequestEntry {
    return entry({
      request: {
        request_id: 'r2',
        kind: 'share.revoke',
        status: 'pending',
        created_at: Date.now() / 1000,
        expires_at: Date.now() / 1000 + 600,
        items: [{ id: 'a' }, { id: 'b' }],
        card: {
          'zh-TW': {
            title: '要撤銷這 2 個分享連結嗎？',
            lines: ['lead 想撤銷兩個分享連結。', '網址：https://share.example.com/s/abc'],
            items: [{ id: 'a', lines: ['設計審查'] }, { id: 'b', lines: ['版本說明草稿'] }],
            warning: { tone: 'danger', text: '拿到連結的人會立刻打不開，撤銷後無法復原' },
            approve_label: '撤銷 2 個連結',
            reject_label: '不要撤銷',
            ...card,
          },
        },
      },
      ...over,
    })
  }

  it('shows the card\'s own button words, a red go-ahead for a deletion', () => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(revokeEntry())
    const approve = wrapper.get('[data-act="approve"]')
    expect(approve.text()).toBe('撤銷 2 個連結')
    expect(approve.classes()).toContain('cr-danger')
    expect(wrapper.get('[data-act="reject"]').text()).toBe('不要撤銷')
    const warning = wrapper.get('[data-testid="change-request-warning"]')
    expect(warning.attributes('data-tone')).toBe('danger')
    expect(warning.text()).toContain('安全警告')
    expect(warning.text()).toContain('拿到連結的人會立刻打不開，撤銷後無法復原')
  })

  it('puts a line with an address in the grey box', () => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(revokeEntry())
    expect(wrapper.get('[data-testid="change-request-destination"]').text()).toBe('網址：https://share.example.com/s/abc')
    expect(wrapper.get('.cr-text').text()).not.toContain('https://')
    expect(wrapper.get('.cr-text').text()).toContain('lead 想撤銷兩個分享連結。')
  })

  it('shows the card\'s destination in the grey box', () => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(revokeEntry({}, { destination: 'https://api.example.com/v1', lines: ['lead 想同步資料。'] }))
    expect(wrapper.get('[data-testid="change-request-destination"]').text()).toBe('https://api.example.com/v1')
    expect(wrapper.get('.cr-text').text()).not.toContain('https://')
  })

  it('counts a ticked subset in the usual words', () => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(revokeEntry({ selected: ['a'] }))
    expect(wrapper.get('[data-act="approve"]').text()).toBe('執行（1 項）')
  })

  it('counts a ticked subset in the card\'s own words when it gives them', () => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(revokeEntry({ selected: ['a'] }, { approve_label_template: '撤銷 {n} 個連結' }))
    expect(wrapper.get('[data-act="approve"]').text()).toBe('撤銷 1 個連結')
  })

  it('follows the card on whether the change can be taken back', () => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(revokeEntry({}, { destructive: false }))
    expect(wrapper.get('[data-act="approve"]').classes()).not.toContain('cr-danger')
    wrapper.unmount()
    const e = revokeEntry({}, { destructive: true })
    e.request.kind = 'account.delete_custom'
    const second = mountCard(e)
    expect(second.wrapper.get('[data-act="approve"]').classes()).toContain('cr-danger')
  })

  it('says who asked, and goes to that pane on a click', async () => {
    i18n.global.locale.value = 'zh-TW'
    const e = revokeEntry()
    e.request.requester = { kind: 'pane', pane_id: 'p1', pane_name: 'lead' }
    const { wrapper, a } = mountCard(e)
    const who = wrapper.get('[data-testid="change-request-requested-by"]')
    expect(who.text()).toBe('lead 提出')
    await who.trigger('click')
    expect(a.showPane).toHaveBeenCalledWith('p1')
    expect(a.decide).not.toHaveBeenCalled()
  })

  it('names a pane this window does not have without offering to go there', () => {
    i18n.global.locale.value = 'zh-TW'
    const e = revokeEntry()
    e.request.requester = { kind: 'pane', pane_id: 'p9', pane_name: 'lead' }
    const a = actions()
    a.askingPane.mockReturnValue(null)
    const { wrapper } = mountCard(e, a)
    expect(a.askingPane).toHaveBeenCalledWith(e.request)
    expect(wrapper.get('[data-testid="change-request-requested-by"]').text()).toBe('lead 提出')
    expect(wrapper.find('[data-act="show-pane"]').exists()).toBe(false)
  })

  it('names the pane here for a request that came without a name, and goes there', async () => {
    i18n.global.locale.value = 'zh-TW'
    // A start in a new folder: the card has no words for who asked, and the request no name.
    const e = revokeEntry({}, { requested_by: '' })
    e.request.kind = 'folder.start'
    e.request.requester = { kind: 'pane', pane_id: 'p1', workspace: '/w' }
    const a = actions()
    a.askingPane.mockReturnValue('p2')
    a.paneName.mockImplementation((id: string) => (id === 'p2' ? '後台' : ''))
    const { wrapper } = mountCard(e, a)
    const who = wrapper.get('[data-testid="change-request-requested-by"]')
    expect(who.text()).toBe('後台 提出')
    await who.trigger('click')
    expect(a.showPane).toHaveBeenCalledWith('p2')
  })

  it('adds no name of its own to another kind whose card says no one asked', () => {
    i18n.global.locale.value = 'zh-TW'
    // The backend found no pane by that id: its title says an outside tool asks.
    const e = revokeEntry({}, { requested_by: '' })
    e.request.requester = { kind: 'pane', pane_id: 'p1' }
    const a = actions()
    a.paneName.mockImplementation(() => '後台')
    const { wrapper } = mountCard(e, a)
    expect(wrapper.find('[data-testid="change-request-requested-by"]').exists()).toBe(false)
  })

  it('has nowhere to go for a request no pane made', () => {
    i18n.global.locale.value = 'zh-TW'
    const e = revokeEntry({}, { requested_by: 'lead 提出' })
    e.request.requester = { kind: 'mcp' }
    const { wrapper } = mountCard(e)
    expect(wrapper.get('[data-testid="change-request-requested-by"]').element.tagName).toBe('DIV')
    expect(wrapper.find('[data-act="show-pane"]').exists()).toBe(false)
  })

  it('makes the asking pane\'s name safe to show', () => {
    i18n.global.locale.value = 'zh-TW'
    const e = revokeEntry()
    e.request.requester = { kind: 'pane', pane_id: 'p1', pane_name: 'le\u202Ead\u200b\n  x' + 'y'.repeat(60) }
    const { wrapper } = mountCard(e)
    const text = wrapper.get('[data-testid="change-request-requested-by"]').text()
    expect(text).not.toMatch(/[\u202A-\u202E\u200B\n]/)
    expect(text.startsWith('le ad x')).toBe(true)
    expect(text).toContain('…')
    expect([...text.replace(' 提出', '')].length).toBe(41)
  })

  it('makes the card\'s own "requested by" line safe to show, at most 80 characters', () => {
    i18n.global.locale.value = 'zh-TW'
    const e = revokeEntry({}, { requested_by: 'le\u202Ead\u200b\n  x' + 'y'.repeat(100) + ' 提出' })
    const { wrapper } = mountCard(e)
    const text = wrapper.get('[data-testid="change-request-requested-by"]').text()
    expect(text).not.toMatch(/[\u202A-\u202E\u200B\n]/)
    expect(text.startsWith('le ad x')).toBe(true)
    expect([...text].length).toBe(81)
    expect(text.endsWith('…')).toBe(true)
  })

  it('uses the card\'s own words for who asked', () => {
    i18n.global.locale.value = 'zh-TW'
    const e = revokeEntry({}, { requested_by: 'lead 提出' })
    e.request.requester = { kind: 'pane', pane_id: 'p1', pane_name: 'ignored' }
    const { wrapper } = mountCard(e)
    expect(wrapper.get('[data-testid="change-request-requested-by"]').text()).toBe('lead 提出')
  })

  it('keeps a red go-ahead for a deletion without a warning, and a blue one under a milder warning', () => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(revokeEntry({}, { warning: null }))
    expect(wrapper.get('[data-act="approve"]').classes()).toContain('cr-danger')
    wrapper.unmount()
    const milder = mountCard(revokeEntry({}, { warning: { tone: 'warn', text: '會改變帳號設定' } }))
    expect(milder.wrapper.get('[data-act="approve"]').classes()).not.toContain('cr-danger')
  })

  it('keeps a blue go-ahead when nothing is deleted', () => {
    i18n.global.locale.value = 'zh-TW'
    const e = revokeEntry({}, { approve_label: '取消限制', reject_label: '保持限制' })
    e.request.kind = 'plugin.network_off'
    const { wrapper } = mountCard(e)
    expect(wrapper.get('[data-act="approve"]').text()).toBe('取消限制')
    expect(wrapper.get('[data-act="approve"]').classes()).not.toContain('cr-danger')
  })

  it.each(['warn', 'info'] as const)('shows a %s warning without the security title', (tone) => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(revokeEntry({}, { warning: { tone, text: '會改變帳號設定' } }))
    const warning = wrapper.get('[data-testid="change-request-warning"]')
    expect(warning.classes()).toContain(`cr-warning-${tone}`)
    expect(warning.text()).toBe('會改變帳號設定')
  })

  it('has no warning and the usual buttons for a card without them', () => {
    i18n.global.locale.value = 'zh-TW'
    const { wrapper } = mountCard(entry())
    expect(wrapper.find('[data-testid="change-request-warning"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="change-request-destination"]').exists()).toBe(false)
    expect(wrapper.get('[data-act="approve"]').classes()).not.toContain('cr-danger')
  })

  describe('a start in a new folder', () => {
    function mountIn(kind: string, focusOn: 'body' | 'this pane' | 'another pane') {
      const paneEl = document.createElement('div')
      paneEl.dataset.paneId = 'p1'
      const other = document.createElement('div')
      document.body.append(paneEl, other)
      const input = document.createElement('input')
      ;(focusOn === 'another pane' ? other : paneEl).append(input)
      if (focusOn !== 'body') input.focus()
      const host = document.createElement('div')
      paneEl.append(host)
      const e = entry()
      e.request.kind = kind
      wrapper = mount(ChangeRequestCard, {
        props: { entry: e, actions: actions(), variant: 'pane' }, global: { plugins: [i18n] }, attachTo: host,
      })
      const act = (document.activeElement as HTMLElement | null)?.dataset.act
      const inputKept = document.activeElement === input
      wrapper.unmount()
      wrapper = undefined
      paneEl.remove()
      other.remove()
      return { act, inputKept }
    }

    it.each(['body', 'this pane'] as const)('has the focus on its "no" (focus was on %s)', (focusOn) => {
      expect(mountIn('folder.start', focusOn).act).toBe('reject')
    })

    it('leaves the user in the pane they type in, and other cards as they were', () => {
      expect(mountIn('folder.start', 'another pane').inputKept).toBe(true)
      expect(mountIn('plan.pin', 'this pane').inputKept).toBe(true)
    })
  })


  it('on its pane has no line of who asked, no dot and no age: the pane says it', () => {
    const e = entry()
    e.request.requester = { kind: 'pane', pane_id: 'p1', pane_name: 'lead' }
    const { wrapper } = mountCard(e, actions(), 'pane')
    expect(wrapper.classes()).toContain('cr-pane')
    expect(wrapper.find('[data-testid="change-request-requested-by"]').exists()).toBe(false)
    expect(wrapper.find('.cr-dot').exists()).toBe(false)
    expect(wrapper.find('[data-testid="change-request-age"]').exists()).toBe(false)
  })

  it('on two panes waiting for one folder, leaves the keyboard where the first card put it', () => {
    const panes = ['p1', 'p2'].map((id) => {
      const el = document.createElement('div')
      el.dataset.paneId = id
      document.body.append(el)
      const host = document.createElement('div')
      el.append(host)
      return host
    })
    const e = entry()
    e.request.kind = 'folder.start'
    ;(document.activeElement as HTMLElement | null)?.blur()
    const first = mount(ChangeRequestCard, { props: { entry: e, actions: actions(), variant: 'pane' }, global: { plugins: [i18n] }, attachTo: panes[0] })
    const second = mount(ChangeRequestCard, { props: { entry: e, actions: actions(), variant: 'pane' }, global: { plugins: [i18n] }, attachTo: panes[1] })
    try {
      expect(document.activeElement).toBe(first.get('[data-act="reject"]').element)
      expect(second.element.contains(document.activeElement)).toBe(false)
    } finally {
      first.unmount()
      second.unmount()
      for (const host of panes) host.parentElement?.remove()
    }
  })
})
