// @vitest-environment happy-dom
// The "♥ Favorites" tab sits after the run-group tabs. It is only another way
// of looking at panes: choosing it asks App for the synthetic 'favorites' key,
// and it carries no rename, close, drag or drop of its own.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import StageTabBar, { type TabItem } from '../StageTabBar.vue'

const tabs: TabItem[] = [
  { key: 'rg-1', label: 'Main', count: 2, live: 2, type: 'stage', status: 'active' },
  { key: 'manual', label: 'Manual', count: 1, live: 1, type: 'manual', status: 'idle' },
]

function mountBar(props: Record<string, unknown> = {}) {
  return mount(StageTabBar, {
    props: { tabs, modelValue: 'rg-1', ...props },
    global: { plugins: [i18n] },
  })
}

describe('StageTabBar – favorites tab', () => {
  it('is absent unless App asks for it', () => {
    expect(mountBar().find('[data-testid="favorites-tab"]').exists()).toBe(false)
  })

  it('renders after the run-group tabs with the hearted count', () => {
    const bar = mountBar({ showFavorites: true, favoritesCount: 2 })
    const roles = bar.findAll('[role="tab"]')
    expect(roles).toHaveLength(3)
    const fav = roles[2]
    expect(fav.attributes('data-testid')).toBe('favorites-tab')
    expect(fav.get('.tab-count').text()).toBe('2')
    expect(fav.find('.tab-close').exists()).toBe(false)
    expect(fav.attributes('draggable')).toBeUndefined()
  })

  it('emits the synthetic favorites key on click', async () => {
    const bar = mountBar({ showFavorites: true, favoritesCount: 1 })
    await bar.get('[data-testid="favorites-tab"]').trigger('click')
    expect(bar.emitted('update:modelValue')).toEqual([['favorites']])
  })

  it('is the active tab only while modelValue is favorites', () => {
    const off = mountBar({ showFavorites: true, favoritesCount: 1 })
    expect(off.get('[data-testid="favorites-tab"]').classes()).not.toContain('active')
    const on = mountBar({ showFavorites: true, favoritesCount: 1, modelValue: 'favorites' })
    expect(on.get('[data-testid="favorites-tab"]').classes()).toContain('active')
    expect(on.get('[data-testid="favorites-tab"]').attributes('aria-selected')).toBe('true')
    expect(on.get('.tab-type-stage').classes()).not.toContain('active')
  })
})
