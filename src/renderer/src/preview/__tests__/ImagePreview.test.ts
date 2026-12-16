// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import ImagePreview from '../ImagePreview.vue'

const items = [{ src: 'data:a', caption: 'open · /checkout' }, { src: 'data:b', caption: 'screenshot' }]

describe('ImagePreview', () => {
  it('shows the picture it was opened at and pages through the others', async () => {
    const w = mount(ImagePreview, { props: { items, index: 1 }, global: { plugins: [i18n] } })
    expect(w.find('img').attributes('src')).toBe('data:b')
    expect(w.text()).toContain('2 / 2')
    expect(w.find('[data-testid="preview-image-next"]').attributes('disabled')).toBeDefined()
    await w.find('[data-testid="preview-image-prev"]').trigger('click')
    expect(w.find('img').attributes('src')).toBe('data:a')
    expect(w.text()).toContain('open · /checkout')
  })

  it('has no paging for one picture', () => {
    const w = mount(ImagePreview, { props: { items: items.slice(0, 1), index: 0 }, global: { plugins: [i18n] } })
    expect(w.find('[data-testid="preview-image-prev"]').exists()).toBe(false)
  })
})
