// @vitest-environment happy-dom
// The Token panel's "where tokens go" card.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import TokenByOrigin from '../TokenByOrigin.vue'
import { fmtShare, originPurposes, type OriginRow } from '../../lib/tokenOrigins'

const row = (origin: string, pane: string, tokens: number, vendor = 'claude'): OriginRow =>
  ({ origin, pane, vendor, calls: 1, tokens })

let wrapper: VueWrapper | null = null

async function show(rows: OriginRow[], names: Record<string, string> = {}, range: 'day' | 'week' = 'week') {
  const send = vi.fn(async () => ({ ok: true, payload: { ok: true, rows, pane_names: names } }))
  const backend = { status: ref('connected'), send, on: () => () => {} }
  wrapper = mount(TokenByOrigin, {
    props: { backend: backend as never, workspacePath: '/ws', range },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  return { w: wrapper, send }
}

beforeEach(() => {
  i18n.global.locale.value = 'en-US'
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(2026, 10, 5, 12, 0))
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.useRealTimers()
})

describe('originPurposes', () => {
  it('sorts by size with other and unclassified last, and shares add up to the whole', () => {
    const list = originPurposes([row('', 'a', 500), row('other', 'a', 300), row('typed', 'a', 50), row('pane', 'a', 150)], {})
    expect(list.map((p) => p.id)).toEqual(['pane', 'typed', 'other', 'unclassified'])
    expect(list.reduce((sum, p) => sum + p.pct, 0)).toBeCloseTo(100)
  })

  it('a category this build does not know is unclassified, not dropped', () => {
    expect(originPurposes([row('toString', 'a', 1), row('future', 'a', 1)], {}).map((p) => [p.id, p.tokens]))
      .toEqual([['unclassified', 2]])
  })

  it('merges a pane reopened under the same name, keeps CLIs apart', () => {
    const [p] = originPurposes(
      [row('typed', 'old', 10), row('typed', 'new', 30), row('typed', 'x', 60, 'codex')],
      { old: 'Reviewer', new: 'Reviewer', x: 'Reviewer' },
    )
    expect(p.panes.map((x) => [x.name, x.vendor, x.tokens])).toEqual([['Reviewer', 'codex', 60], ['Reviewer', 'claude', 40]])
  })

  it('a sliver is not shown as zero', () => {
    expect([fmtShare(0.04), fmtShare(12.34), fmtShare(100)]).toEqual(['<0.1%', '12.3%', '100.0%'])
  })
})

describe('TokenByOrigin', () => {
  it('asks for the range in local days and shows one row per purpose', async () => {
    const { w, send } = await show([row('typed', 'p1', 300), row('background', 'p1', 700)], { p1: 'Reviewer' })
    expect(send).toHaveBeenCalledWith('tokens.origin_report', expect.objectContaining({
      cwd: '/ws', since: '2026-11-02', until: '2026-11-08',
    }))
    expect(w.findAll('[data-origin]').map((r) => r.text())).toEqual([
      expect.stringContaining('70.0%'), expect.stringContaining('30.0%'),
    ])
    expect(w.findAll('.seg')).toHaveLength(2)
    expect(w.text()).toContain('Share of tokens')
    await w.setProps({ range: 'day' })
    expect(send).toHaveBeenLastCalledWith('tokens.origin_report', expect.objectContaining({
      since: '2026-11-05', until: '2026-11-05',
    }))
  })

  it('opens a purpose to its panes and CLIs, one at a time', async () => {
    const { w } = await show(
      [row('typed', 'p1', 300), row('typed', 'gone', 100, 'codex'), row('pane', 'p1', 50)], { p1: 'Reviewer' })
    expect(w.find('[data-part="detail"]').exists()).toBe(false)
    await w.find('[data-origin="typed"]').trigger('click')
    const panes = w.findAll('[data-row="pane"]').map((r) => r.text())
    expect(panes[0]).toContain('Reviewer')
    expect(panes[0]).toContain('75.0%')
    expect(panes[1]).toContain('Unnamed pane')
    expect(panes[1]).not.toContain('gone')
    await w.find('[data-origin="pane"]').trigger('click')
    expect(w.findAll('[data-part="detail"]')).toHaveLength(1)
    await w.find('[data-origin="pane"]').trigger('click')
    expect(w.find('[data-part="detail"]').exists()).toBe(false)
  })

  it('counts the panes past the ones it lists', async () => {
    const rows = Array.from({ length: 11 }, (_, i) => row('typed', `p${i}`, 10 + i))
    const { w } = await show(rows, Object.fromEntries(rows.map((r) => [r.pane, r.pane])))
    await w.find('[data-origin="typed"]').trigger('click')
    expect(w.findAll('[data-row="pane"]')).toHaveLength(8)
    expect(w.find('[data-part="more"]').text()).toBe('3 more panes')
  })

  it('says so when the range has no calls', async () => {
    const { w } = await show([])
    expect(w.find('[data-part="empty"]').exists()).toBe(true)
    expect(w.find('.card').exists()).toBe(false)
  })

  it('everything unclassified is one full row', async () => {
    const { w } = await show([row('', 'p1', 5)])
    expect(w.findAll('[data-origin]')).toHaveLength(1)
    expect(w.find('[data-origin="unclassified"]').text()).toContain('100.0%')
  })
})
