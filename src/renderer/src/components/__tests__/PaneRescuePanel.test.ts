// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import PaneRescuePanel, { type PaneRescuePanelRow } from '../PaneRescuePanel.vue'

const t = i18n.global.t
let mounted: ReturnType<typeof mount> | null = null

const exited = (paneId: string, over: Partial<PaneRescuePanelRow> = {}): PaneRescuePanelRow => ({
  paneId, name: paneId, workspaceLabel: 'ws', problems: ['exited'], remedies: ['reopen'],
  needsUser: [], waiting: [], suggestClose: false, held: false, missed: 0, ...over,
})

function open(rows: PaneRescuePanelRow[]) {
  mounted = mount(PaneRescuePanel, {
    props: { open: true, rows, busy: [], scanning: false },
    global: { plugins: [i18n] },
    attachTo: document.body,
  })
  return mounted
}

const rowText = (paneId: string): string => document.querySelector(`[data-pane="${paneId}"] .act`)?.textContent?.trim() ?? ''

describe('PaneRescuePanel', () => {
  afterEach(() => {
    mounted?.unmount()
    mounted = null
  })

  it('offers Bring back on every exited pane and counts each in Bring back all', () => {
    open([exited('a'), exited('b')])
    expect(rowText('a')).toBe(t('rescue.panel.rescue'))
    expect(rowText('b')).toBe(t('rescue.panel.rescue'))
    expect(document.body.textContent).toContain(t('rescue.panel.rescue-all', { count: 2 }))
  })

  // 0.2.55 screenshot report #22: an exited pane kept back because work ran
  // under it read "Clears on its own", which an ended CLI never does.
  it('says work still runs under an exited pane it holds back, never that it clears on its own', () => {
    open([exited('a'), exited('b', { remedies: [], held: true })])
    expect(rowText('b')).toBe(t('rescue.panel.held'))
    expect(rowText('b')).not.toBe(t('rescue.panel.waiting'))
    expect(document.body.textContent).toContain(t('rescue.panel.rescue-all', { count: 1 }))
  })

  it('keeps Clears on its own for a pane that is only waiting', () => {
    open([exited('a', { problems: ['quota'], remedies: [], waiting: ['quota'] })])
    expect(rowText('a')).toBe(t('rescue.panel.waiting'))
  })
})
