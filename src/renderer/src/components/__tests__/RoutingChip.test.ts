// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { AGENT_SPECS } from '@navide/plugin-shell'
import { i18n } from '@navide/plugin-ui/foundation'
import RoutingChip from '../RoutingChip.vue'
import type { TaskRouting } from '../../lib/taskRouting'

const label = (key: string) => AGENT_SPECS.find((s) => s.agentKey === key)!.label
const skip = (agent: string, reason: string, rank: number) =>
  ({ rank, agent, model: '', effort: '', account: '', reason })

function chip(routing?: TaskRouting) {
  return mount(RoutingChip, { props: { routing }, global: { plugins: [i18n] } })
}

describe('RoutingChip', () => {
  it('names the category and the CLI it opened on', () => {
    const el = chip({ category: 'review', layer: 'global', rank: 1, skipped: [], overridden: [], agent: 'codex' })
      .get('[data-testid="routing-pane-chip"]')
    expect(el.text()).toBe(`review → ${label('codex')}`)
    expect(el.attributes('title')).toBe([
      i18n.global.t('pane.routing.source-global'),
      i18n.global.t('pane.routing.pick', { rank: 1 }),
    ].join('\n'))
  })

  it('lists each pick passed over with its reason, and where the list came from', () => {
    const title = chip({
      category: 'docs', layer: 'project', rank: 3, overridden: [], agent: 'copilot',
      skipped: [skip('claude', 'no-quota', 1), skip('codex', 'something-new', 2)],
    }).get('[data-testid="routing-pane-chip"]').attributes('title')!
    const lines = title.split('\n')
    expect(lines).toEqual([
      i18n.global.t('pane.routing.source-project'),
      i18n.global.t('pane.routing.pick', { rank: 3 }),
      `${label('claude')} — ${i18n.global.t('pane.routing.reason.no-quota')}`,
      `${label('codex')} — ${i18n.global.t('pane.routing.reason.other')}`,
    ])
    // Real strings, not raw keys.
    expect(lines.some((l) => l.includes('pane.routing'))).toBe(false)
  })

  it('says when the request itself chose the list, and falls back to the key for an unknown CLI', () => {
    const el = chip({ category: 'x', layer: 'command', rank: 1, skipped: [], overridden: [], agent: 'not-a-cli' })
      .get('[data-testid="routing-pane-chip"]')
    expect(el.text()).toBe('x → not-a-cli')
    expect(el.attributes('title')).toContain(i18n.global.t('pane.routing.source-command'))
  })

  it('renders nothing for a pane not opened by category', () => {
    expect(chip().find('[data-testid="routing-pane-chip"]').exists()).toBe(false)
  })
})
