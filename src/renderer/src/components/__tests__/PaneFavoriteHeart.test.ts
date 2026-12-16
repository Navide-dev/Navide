// @vitest-environment happy-dom
// The heart beside a pane's name, shared by the pane header, the sidebar row
// and the pane card, so all three read and toggle the same way.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import PaneFavoriteHeart from '../PaneFavoriteHeart.vue'

function mountHeart(on: boolean) {
  return mount(PaneFavoriteHeart, { props: { on }, global: { plugins: [i18n] } })
}

describe('PaneFavoriteHeart', () => {
  it('marks a hearted pane as pressed and filled', () => {
    const heart = mountHeart(true)
    expect(heart.classes()).toContain('on')
    expect(heart.attributes('aria-pressed')).toBe('true')
    expect(heart.attributes('aria-label')).toBe(i18n.global.t('pane.favorite.remove'))
  })

  it('offers to add an unhearted pane', () => {
    const heart = mountHeart(false)
    expect(heart.classes()).not.toContain('on')
    expect(heart.attributes('aria-pressed')).toBe('false')
    expect(heart.attributes('aria-label')).toBe(i18n.global.t('pane.favorite.add'))
  })

  it('emits toggle on click without letting the click reach the row', async () => {
    const heart = mountHeart(false)
    const rowClick = { count: 0 }
    heart.element.parentElement?.addEventListener('click', () => { rowClick.count++ })
    await heart.trigger('click')
    expect(heart.emitted('toggle')).toHaveLength(1)
    expect(rowClick.count).toBe(0)
  })
})
