// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import ChangeLogPane from '../ChangeLogPane.vue'

const t = i18n.global.t
const NOW = new Date(2026, 11, 25, 15, 0).getTime()
const q = (id: string) => `[data-testid="${id}"]`

function gate(id: string, more: Record<string, unknown> = {}): Record<string, unknown> {
  return { id, source: 'gate', ts: NOW / 1000 - 60, kind: 'memory.update', who: 'lead', undo: 'yes', read_outside: false,
    what: 'Edited an instruction file', name: 'CLAUDE.md', was: '', now: '', ...more }
}

async function mountPane(changes: Array<Record<string, unknown>>, replies: Record<string, unknown> = {}, total = changes.length) {
  const send = vi.fn(async (type: string, _payload: Record<string, unknown> = {}) => ({
    ok: true, payload: replies[type] ?? { ok: true, changes, total },
  }))
  const wrapper = mount(ChangeLogPane, {
    props: { backend: { send, status: ref('connected') } as never },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  const sent = (type: string) => send.mock.calls.filter((call) => call[0] === type).map((call) => call[1])
  return { wrapper, sent }
}

beforeEach(() => {
  i18n.global.locale.value = 'en-US'
  vi.useFakeTimers({ now: NOW, toFake: ['Date', 'setTimeout', 'clearTimeout'] })
})
afterEach(() => { vi.useRealTimers() })

describe('ChangeLogPane', () => {
  it('lists the changes by day, with who made each', async () => {
    const { wrapper, sent } = await mountPane([
      gate('a', { read_outside: true }),
      gate('b', { ts: NOW / 1000 - 86_400, who: '', was: 'daily 03:00', now: 'daily 05:00' }),
    ])
    expect(sent('change_log.list')).toEqual([{ lang: 'en-US', query: '', undoable: false, offset: 0 }])
    expect(wrapper.findAll('.settings-section-label').map((l) => l.text())).toEqual(['today', 'yesterday'])
    const [first, second] = wrapper.findAll(q('change-log-row'))
    expect(first.text()).toContain('lead')
    expect(first.text()).toContain(t('changeLog.filterOutside'))
    expect(second.text()).toContain(t('settings-agent.an-agent'))
    expect(second.text()).toContain('daily 03:00 → daily 05:00')
  })

  it('says when there is nothing, and when nothing matches', async () => {
    const { wrapper, sent } = await mountPane([])
    expect(wrapper.find(q('change-log-empty')).text()).toBe(t('changeLog.empty'))
    await wrapper.find(q('change-log-search')).setValue('nightly')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(sent('change_log.list').at(-1)).toMatchObject({ query: 'nightly', offset: 0 })
    expect(wrapper.find(q('change-log-empty')).text()).toBe(t('changeLog.noMatch'))
  })

  it('opens a row to what it was, with keys hidden', async () => {
    const { wrapper, sent } = await mountPane([gate('a', { undo: 'no' })], {
      'change_log.detail': { ok: true, before: { modified: 1, text: 'use <redacted>' }, after: { modified: 2, size: 9 } },
    })
    await wrapper.find(q('change-log-open')).trigger('click')
    await flushPromises()
    expect(sent('change_log.detail')).toEqual([{ id: 'a' }])
    expect(wrapper.find(q('change-log-before')).text()).toBe('use ••••')
    expect(wrapper.find(q('change-log-after')).exists()).toBe(false)
    expect(wrapper.find(q('change-log-detail')).text()).toContain(t('changeLog.hidden'))
    expect(wrapper.find(q('change-log-no-undo')).exists()).toBe(true)
    expect(wrapper.find(q('change-log-undo')).exists()).toBe(false)
  })

  it('opens an edited file to what it was and what it is now', async () => {
    const { wrapper } = await mountPane([gate('a')], {
      'change_log.detail': { ok: true, before: { modified: 1, workspace: '/w', text: 'old' }, after: { modified: 2, size: 3, text: 'new' } },
    })
    await wrapper.find(q('change-log-open')).trigger('click')
    await flushPromises()
    expect(wrapper.find(q('change-log-before')).text()).toBe('old')
    expect(wrapper.find(q('change-log-after')).text()).toBe('new')
  })

  it('leaves out which CLI an account is for, which would read as a hidden key', async () => {
    const { wrapper } = await mountPane([gate('a', { kind: 'account.delete', undo: 'no' })], {
      'change_log.detail': { ok: true, before: { id: 'x', agentKey: '<redacted>', name: 'Work' }, after: null },
    })
    await wrapper.find(q('change-log-open')).trigger('click')
    await flushPromises()
    expect(wrapper.find(q('change-log-before')).text()).toBe('Work')
    expect(wrapper.find(q('change-log-detail')).text()).not.toContain(t('changeLog.hidden'))
  })

  it('names each field in words, and leaves out the ones that only carry it out', async () => {
    const job = { id: 'j', name: 'Nightly', enabled: true, owner: { kind: 'pane', pane_id: 'p' }, updated_by: 'x',
      schedule: { kind: 'daily', at: '09:00', tz: Intl.DateTimeFormat().resolvedOptions().timeZone },
      action: { kind: 'message', workspace: '/w', pane_id: 'p', pane_name: 'lead', text: 'go' }, policy: { timeout_s: 1800 } }
    const { wrapper } = await mountPane([gate('a', { kind: 'scheduler.update' })], {
      'change_log.detail': { ok: true, before: job,
        after: { ...job, schedule: { ...job.schedule, at: '10:00' }, action: { ...job.action, text: 'stop' } } },
    })
    await wrapper.find(q('change-log-open')).trigger('click')
    await flushPromises()
    expect(wrapper.find(q('change-log-before')).text()).toBe(
      `${t('executions.detail.schedule')}: ${t('scheduler.daily-at', { time: '09:00' })}\n${t('scheduler.editor.text')}: go`)
    expect(wrapper.find(q('change-log-after')).text()).toBe(
      `${t('executions.detail.schedule')}: ${t('scheduler.daily-at', { time: '10:00' })}\n${t('scheduler.editor.text')}: stop`)
  })

  it.each([
    ['plan.approve', { stage: 'in-review' }, { stage: 'approved' }, 'pane.plans.stage-in-review', 'pane.plans.stage-approved'],
    ['mcp_server.update', { transport: 'stdio' }, { transport: 'sse' }, 'settings.mcp.transport-local', 'settings.mcp.transport-remote'],
    ['failover.policy', { mode: 'off' }, { mode: 'auto' }, 'usage.failover-mode-off', 'usage.failover-mode-auto'],
    ['app_update.settings', { channel: 'stable' }, { channel: 'beta' }, 'updater.channel-stable', 'updater.channel-beta'],
  ])('reads a value kept as a code in words: %s', async (kind, before, after, was, now) => {
    const { wrapper } = await mountPane([gate('a', { kind })], { 'change_log.detail': { ok: true, before, after } })
    await wrapper.find(q('change-log-open')).trigger('click')
    await flushPromises()
    expect([wrapper.find(q('change-log-before')).text(), wrapper.find(q('change-log-after')).text()]).toEqual([t(was), t(now)])
  })

  it.each([
    ['share.import', { text: 'same' }, { text: 'same', action: 'overwrite' }, 'same'],
    ['mcp_server.update', { command: 'run' }, { command: 'run', args: ['--fast'] }, 'run'],
    ['group_chat.update', { commander_id: 'a' }, { commander_id: 'b' }, null],
  ])('does not call a kept record unkept: %s', async (kind, before, after, shown) => {
    const { wrapper } = await mountPane([gate('a', { kind, undo: 'no' })], { 'change_log.detail': { ok: true, before, after } })
    await wrapper.find(q('change-log-open')).trigger('click')
    await flushPromises()
    expect(wrapper.find(q('change-log-missing')).exists()).toBe(false)
    const was = wrapper.find(q('change-log-before'))
    expect(was.exists() ? was.text() : null).toBe(shown)
  })

  it.each([['share.import', { not_kept: true }], ['memory.restore', { modified: 1 }]])(
    'still says so when it was not kept: %s', async (kind, before) => {
      const { wrapper } = await mountPane([gate('a', { kind, undo: 'no' })], { 'change_log.detail': { ok: true, before, after: { modified: 2 } } })
      await wrapper.find(q('change-log-open')).trigger('click')
      await flushPromises()
      expect(wrapper.find(q('change-log-missing')).text()).toBe(t('changeLog.noBefore'))
    })

  it('leaves out a value there are no words for', async () => {
    const { wrapper } = await mountPane([gate('a', { kind: 'skill.update' })], {
      'change_log.detail': { ok: true, before: { fields: { description: 'old', effort: 'low', mode: 'off' } },
        after: { fields: { description: 'new', effort: 'high', mode: 'auto' } } },
    })
    await wrapper.find(q('change-log-open')).trigger('click')
    await flushPromises()
    // "mode" is the skill's own field here, so it stays as the user wrote it.
    expect(wrapper.find(q('change-log-before')).text()).toBe(`${t('settings.skills.description')}: old\nmode: off`)
  })

  it('reads a skill by its fields, not as a block of them', async () => {
    const { wrapper } = await mountPane([gate('a', { kind: 'skill.update' })], {
      'change_log.detail': { ok: true,
        before: { revision: 'r1', fields: { name: 's', description: 'old', license: 'MIT' }, body: 'one' },
        after: { revision: 'r2', fields: { name: 's', description: 'new', license: 'GPL' }, body: 'one' } },
    })
    await wrapper.find(q('change-log-open')).trigger('click')
    await flushPromises()
    expect(wrapper.find(q('change-log-after')).text()).toBe(`${t('settings.skills.description')}: new\nlicense: GPL`)
  })

  it('does not open a row whose record says nothing to read', async () => {
    const { wrapper, sent } = await mountPane([gate('a', { kind: 'tab.reorder', undo: 'no' }), gate('b')])
    const [closed, opens] = wrapper.findAll(q('change-log-open'))
    expect([closed.attributes('disabled'), opens.attributes('disabled')]).toEqual(['', undefined])
    await closed.trigger('click')
    await flushPromises()
    expect(wrapper.find(q('change-log-detail')).exists()).toBe(false)
    expect(sent('change_log.detail')).toEqual([])
  })

  it('reads a switch by its two states, not as unrecorded', async () => {
    const { wrapper } = await mountPane([gate('a', { kind: 'pane.mute', undo: 'no' })], {
      'change_log.detail': { ok: true, before: { value: false }, after: { value: true } },
    })
    await wrapper.find(q('change-log-open')).trigger('click')
    await flushPromises()
    expect(wrapper.find(q('change-log-before')).text()).toBe(t('settings-agent.off'))
    expect(wrapper.find(q('change-log-after')).text()).toBe(t('settings-agent.on'))
    expect(wrapper.find(q('change-log-missing')).exists()).toBe(false)
  })

  it.each([
    ['noBefore', { not_kept: true }, false],
    ['noBefore', null, false],
    ['nothingBefore', null, true],
    ['nothingBefore', { modified: 0, text: '' }, true],
  ])('says why there is no earlier content: %s', async (key, before, isNew) => {
    const { wrapper } = await mountPane([gate('a', { undo: 'no' })], {
      'change_log.detail': { ok: true, before, after: null, new: isNew },
    })
    await wrapper.find(q('change-log-open')).trigger('click')
    await flushPromises()
    expect(wrapper.find(q('change-log-missing')).text()).toBe(t(`changeLog.${key}`))
  })

  it('takes one back at a press', async () => {
    const { wrapper, sent } = await mountPane([gate('a')], { 'change_log.undo': { ok: true } })
    await wrapper.find(q('change-log-undo')).trigger('click')
    await flushPromises()
    expect(sent('change_log.undo')).toEqual([{ source: 'gate', id: 'a' }])
    expect(wrapper.find(q('change-log-undo')).exists()).toBe(false)
    expect(wrapper.find(q('change-log-undone')).exists()).toBe(true)
  })

  it('says why one was not taken back, and keeps the button', async () => {
    const { wrapper } = await mountPane([gate('a')], { 'change_log.undo': { ok: false, code: 'changed', error: 'changed' } })
    await wrapper.find(q('change-log-undo')).trigger('click')
    await flushPromises()
    expect(wrapper.find(q('change-log-refused')).text()).toBe(t('changeLog.changed'))
    expect(wrapper.find(q('change-log-undo')).exists()).toBe(true)
  })

  it('shows a setting by its two values, without asking for more', async () => {
    const { wrapper, sent } = await mountPane([{
      id: 's', source: 'setting', ts: NOW / 1000, kind: 'setting.set', who: 'lead', undo: 'yes', read_outside: false,
      key: 'pane.limit', old: 3, new: true, setting: { key: 'pane.limit', title: 'Pane limit', label_key: '', settings_path: '' },
    }])
    await wrapper.find(q('change-log-open')).trigger('click')
    expect(wrapper.text()).toContain('Pane limit')
    expect(wrapper.find(q('change-log-before')).text()).toBe('3')
    expect(wrapper.find(q('change-log-after')).text()).toBe(t('settings-agent.on'))
    expect(sent('change_log.detail')).toEqual([])
  })

  it('marks what cannot be undone, and does not send the user to put it back by hand', async () => {
    const detail = { 'change_log.detail': { ok: true, before: { name: 'Work' }, after: null } }
    for (const [kind, byHand] of [['account.delete', false], ['group_chat.delete', false], ['skill.delete', true]] as const) {
      const { wrapper } = await mountPane([gate('a', { kind, undo: 'no', ...(byHand ? {} : { cannot_undo: 'No way back' }) }), gate('b')], detail)
      const [gone, kept] = wrapper.findAll(q('change-log-row'))
      expect(gone.find(q('change-log-cannot-undo')).exists()).toBe(!byHand)
      if (!byHand) expect(gone.find(q('change-log-cannot-undo')).text()).toBe('No way back')
      expect(kept.find(q('change-log-cannot-undo')).exists()).toBe(false)
      await gone.find(q('change-log-open')).trigger('click')
      await flushPromises()
      expect(wrapper.find(q('change-log-before')).text()).toBe('Work')
      expect(wrapper.find(q('change-log-no-undo')).exists()).toBe(byHand)
    }
  })

  it('marks one that was cut off while it was written', async () => {
    const { wrapper } = await mountPane([gate('a', { undo: 'no', broke_off: true }), gate('b')])
    const [cut, whole] = wrapper.findAll(q('change-log-row'))
    expect(cut.find(q('change-log-broke-off')).text()).toBe(t('changeLog.brokeOff'))
    expect(whole.find(q('change-log-broke-off')).exists()).toBe(false)
  })

  it('leaves none out after one of those that can be undone is', async () => {
    const { wrapper, sent } = await mountPane([gate('a'), gate('b')], { 'change_log.undo': { ok: true } }, 5)
    await wrapper.find(q('change-log-undoable')).trigger('click')
    await flushPromises()
    await wrapper.find(q('change-log-undo')).trigger('click')
    await flushPromises()
    await wrapper.find(q('change-log-more')).trigger('click')
    await flushPromises()
    expect(sent('change_log.list').at(-1)).toMatchObject({ undoable: true, offset: 1 })
  })

  it('still offers the last one after one of those that can be undone is', async () => {
    const all = ['a', 'b', 'c', 'd', 'e']
    const undone = new Set<string>()
    const send = vi.fn(async (type: string, payload: Record<string, unknown> = {}) => {
      if (type === 'change_log.undo') {
        undone.add(payload.id as string)
        return { ok: true, payload: { ok: true } }
      }
      const left = all.filter((id) => !undone.has(id))
      const from = payload.offset as number
      return { ok: true, payload: { ok: true, changes: left.slice(from, from + 2).map((id) => gate(id)), total: left.length } }
    })
    const wrapper = mount(ChangeLogPane, {
      props: { backend: { send, status: ref('connected') } as never },
      global: { plugins: [i18n] },
    })
    await flushPromises()
    await wrapper.find(q('change-log-undoable')).trigger('click')
    await flushPromises()
    await wrapper.find(q('change-log-undo')).trigger('click')
    await flushPromises()
    await wrapper.find(q('change-log-more')).trigger('click')
    await flushPromises()
    expect(wrapper.find(q('change-log-more')).text()).toBe(t('announce.load-more', { count: 1 }))
    await wrapper.find(q('change-log-more')).trigger('click')
    await flushPromises()
    expect(wrapper.findAll(q('change-log-row')).map((row) => row.attributes('data-change'))).toEqual(all)
    expect(wrapper.find(q('change-log-more')).exists()).toBe(false)
  })

  it('asks for the next ones from where the list ends', async () => {
    const { wrapper, sent } = await mountPane([gate('a')], {}, 2)
    await wrapper.find(q('change-log-more')).trigger('click')
    await flushPromises()
    expect(sent('change_log.list').at(-1)).toMatchObject({ offset: 1 })
    expect(wrapper.findAll(q('change-log-row'))).toHaveLength(1)
  })
})
